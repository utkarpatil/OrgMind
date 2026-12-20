"""A department agent: one LangGraph flow shared by all departments, configured by YAML.

    understand ─► plan ─► investigate ─┬─► (tool calls) ─► investigate   (up to max_tool_calls)
                                       └─► reflect ─► respond ─► end
                                                ▲          │
                                                └──────────┘  (once, if claims cite unknown evidence)

understand  code   loads the incident, the causal map and a data overview (no model call)
plan        model  a short plan in words
investigate model  chooses tools; code runs them on the department's MCP server
reflect     model  writes a typed Diagnosis as strict JSON (validated by pydantic)
respond     code   keeps only claims whose cited evidence shows a clear change, withdraws
                   blame on its own department that no evidence supports, runs the
                   outgoing privacy check, and produces the final answer

The model never computes confidence in the root cause for the team: in Phase 3 that is done
in code from the evidence. Here the agent's own confidence is recorded for scoring.
"""
from __future__ import annotations

import importlib
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, TypedDict

import yaml
from langgraph.graph import END, START, StateGraph
from mcp import Client

from llm.client import LLM
from llm.tape import Tape
from mcp_servers.base import INVESTIGATION_META_KEY
from sim.causal_map import EDGES, NODES, root_candidates

from .schemas import Diagnosis, outgoing_violations

CONFIG_DIR = Path(__file__).parent / "config"
MAX_TOOL_RESULT_CHARS = 3500
WINDOW_ARGS = ("baseline_start", "baseline_end", "current_start", "current_end", "start_day", "end_day")


@dataclass
class Incident:
    text: str
    baseline: tuple          # (first day, last day), inclusive
    current: tuple
    investigation_id: str = field(default_factory=lambda: "inv-" + uuid.uuid4().hex[:10])

    def window_defaults(self) -> Dict[str, int]:
        return {"baseline_start": self.baseline[0], "baseline_end": self.baseline[1],
                "current_start": self.current[0], "current_end": self.current[1],
                "start_day": self.baseline[0], "end_day": self.current[1]}


class AgentState(TypedDict, total=False):
    messages: List[dict]
    tool_log: List[dict]
    plan: str
    diagnosis: Optional[dict]
    rejected_claims: List[dict]
    unsupported_claims: List[dict]
    checks: List[str]
    reflect_attempts: int
    privacy_flags: List[str]


def load_config(dept: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / f"{dept}.yaml").read_text())


def mcp_target(config: dict):
    if config.get("mcp_url"):
        return config["mcp_url"]
    module, attr = config["mcp_server"].split(":")
    return getattr(importlib.import_module(module), attr)


PRICE_METRICS = ("avg_unit_price", "unit_price", "price")


def claim_supported(claim: dict, result: Any) -> bool:
    """True if the cited tool result shows a clear change for this claim's metric and segment.

    Rows from find_changes / compare_periods must match metric and segment and be marked
    clear_change. Rows from price_changes support price claims for that product.
    """
    if not isinstance(result, dict):
        return False
    rows = list(result.get("changes") or []) + list(result.get("rows") or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        if "metric" in row:
            if row["metric"] == claim["metric"] and row.get("segment") == claim["segment"] \
                    and row.get("clear_change") is True:
                return True
        elif "product" in row and "new_price" in row:            # a price-list change
            if claim["metric"] in PRICE_METRICS and claim["segment"] in (f"product={row['product']}", "all"):
                return True
    return False


def causal_map_text(dept: str) -> str:
    mine = [f"  {n}: {d}" for n, (owner, d) in NODES.items() if owner == dept]
    others = [f"  {n}: {d}" for n, (owner, d) in NODES.items() if owner != dept]
    edges = [f"  {a} -> {b} ({'+' if s > 0 else '-'})" for a, b, s in EDGES]
    return ("Company cause-and-effect map.\nNodes in your department:\n" + "\n".join(mine) +
            "\nNodes in other departments:\n" + "\n".join(others) +
            "\nLinks (cause -> effect, + same direction, - opposite):\n" + "\n".join(edges) +
            "\nPossible root causes (where a problem can start): " + ", ".join(root_candidates()))


class DepartmentAgent:
    def __init__(self, dept: str, llm: LLM, tape: Optional[Tape] = None, config: Optional[dict] = None):
        self.config = config or load_config(dept)
        self.dept = self.config["dept"]
        self.llm = llm
        self.tape = tape or llm.tape
        self._client: Optional[Client] = None
        self._incident: Optional[Incident] = None
        self._tools: List[dict] = []
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ graph
    def _build_graph(self):
        g = StateGraph(AgentState)
        g.add_node("understand", self.understand)
        g.add_node("plan", self.plan)
        g.add_node("investigate", self.investigate)
        g.add_node("reflect", self.reflect)
        g.add_node("respond", self.respond)
        g.add_edge(START, "understand")
        g.add_edge("understand", "plan")
        g.add_edge("plan", "investigate")
        g.add_conditional_edges("investigate", self._after_investigate, ["investigate", "reflect"])
        g.add_edge("reflect", "respond")
        g.add_conditional_edges("respond", self._after_respond, ["reflect", END])
        return g.compile()

    def _after_investigate(self, state: AgentState) -> str:
        last = state["messages"][-1]
        budget_left = len(state["tool_log"]) < self.config["max_tool_calls"]
        return "investigate" if last["role"] == "tool" and budget_left else "reflect"

    def _after_respond(self, state: AgentState) -> str:
        retry = state.get("rejected_claims") and not (state.get("diagnosis") or {}).get("claims") \
            and state.get("reflect_attempts", 0) < 2
        return "reflect" if retry else END

    # ------------------------------------------------------------------ tools
    async def _call_tool(self, name: str, args: dict) -> dict:
        args = {k: v for k, v in args.items() if v is not None}
        defaults = self._incident.window_defaults()
        schema = next((t["function"]["parameters"] for t in self._tools if t["function"]["name"] == name), None)
        if schema is None:
            return {"error": f"unknown tool {name!r}"}
        for key in schema.get("properties", {}):
            if key in WINDOW_ARGS and key not in args:
                args[key] = defaults[key]          # the small model need not repeat the windows
        request = {"dept": self.dept, "tool": name, "args": args}

        async def live():
            result = await self._client.call_tool(
                name, args, meta={INVESTIGATION_META_KEY: self._incident.investigation_id})
            text = "".join(getattr(c, "text", "") for c in result.content)
            if result.is_error:
                return {"error": text[:500]}
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"text": text}

        return await self.tape.acall("tool", request, live)

    # ------------------------------------------------------------------ nodes
    async def understand(self, state: AgentState) -> AgentState:
        inc = self._incident
        overview = await self._call_tool("overview", {})
        hints = "\n".join(f"- {h}" for h in self.config.get("hints", []))
        system = (f"{self.config['role'].strip()}\n\n{causal_map_text(self.dept)}\n\n"
                  f"How to work:\n{hints}\n- Every claim must cite an evidence_id that a tool returned.\n"
                  "- If your data shows no relevant change, say so: that is a useful answer.\n"
                  "- Never mention individual customers or employees.")
        user = (f"INCIDENT {inc.investigation_id}: {inc.text}\n"
                f"Baseline period: days {inc.baseline[0]}-{inc.baseline[1]}. "
                f"Current period: days {inc.current[0]}-{inc.current[1]}.\n"
                f"Your data overview: {json.dumps(overview)}")
        log = [{"tool": "overview", "args": {}, "result": overview, "evidence_id": overview.get("evidence_id")}]
        return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "tool_log": log, "reflect_attempts": 0, "rejected_claims": [], "privacy_flags": []}

    async def plan(self, state: AgentState) -> AgentState:
        ask = {"role": "user", "content": "Before using tools, write a plan in at most three short "
                                          "sentences: which tools you will call and why."}
        reply = self.llm.chat(state["messages"] + [ask])
        return {"plan": reply.content,
                "messages": state["messages"] + [ask, {"role": "assistant", "content": reply.content}]}

    async def investigate(self, state: AgentState) -> AgentState:
        messages = list(state["messages"])
        if messages[-1]["role"] == "assistant" and not messages[-1].get("tool_calls"):
            messages.append({"role": "user", "content": "Now investigate using the tools. "
                             "When you have enough evidence, reply with a short summary and no tool call."})
        reply = self.llm.chat(messages, tools=self._tools)
        if not reply.tool_calls:
            return {"messages": messages + [{"role": "assistant", "content": reply.content}]}
        budget = self.config["max_tool_calls"] - len(state["tool_log"])
        calls = reply.tool_calls[:max(1, budget)]
        messages.append({"role": "assistant", "content": reply.content, "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.raw_arguments or "{}"}}
            for c in calls]})
        log = list(state["tool_log"])
        for c in calls:
            result = ({"error": f"arguments were not valid JSON: {c.parse_error}"} if c.parse_error
                      else await self._call_tool(c.name, c.arguments))
            log.append({"tool": c.name, "args": c.arguments, "result": result,
                        "evidence_id": result.get("evidence_id") if isinstance(result, dict) else None})
            messages.append({"role": "tool", "tool_call_id": c.id,
                             "content": json.dumps(result)[:MAX_TOOL_RESULT_CHARS]})
        return {"messages": messages, "tool_log": log}

    async def reflect(self, state: AgentState) -> AgentState:
        evidence = [f"{e['evidence_id']} ({e['tool']})" for e in state["tool_log"] if e.get("evidence_id")]
        note = ""
        if state.get("rejected_claims"):
            note = ("\nYour previous claims cited evidence ids that do not exist. "
                    "Use only the evidence ids listed above.")
        ask = {"role": "user", "content":
               "Write your diagnosis as JSON. Evidence ids you may cite: " + ", ".join(evidence) + ".\n"
               "signal_found: did your data change in a way that relates to the incident? "
               "claims: up to 4 of the clearest changes, each citing the evidence_id that showed it. "
               "suspected_cause: the possible root cause most likely behind the incident "
               "(it may be in another department; use \"unknown\" if you cannot tell). "
               "cause_in_my_department: is that root cause inside your department?" + note}
        diagnosis = self.llm.chat_json(state["messages"] + [ask], Diagnosis)
        return {"diagnosis": diagnosis.model_dump(), "reflect_attempts": state.get("reflect_attempts", 0) + 1}

    async def respond(self, state: AgentState) -> AgentState:
        """Check the model's diagnosis against the evidence, in code. The model proposes;
        only what the tool results actually show is allowed to leave the agent."""
        d = dict(state["diagnosis"])
        results = {e["evidence_id"]: e["result"] for e in state["tool_log"] if e.get("evidence_id")}
        unique = list({(c["metric"], c["segment"], c["evidence_id"]): c for c in d["claims"]}.values())
        rejected = [c for c in unique if c["evidence_id"] not in results]          # made-up ids
        cited = [c for c in unique if c["evidence_id"] in results]
        kept = [c for c in cited if claim_supported(c, results[c["evidence_id"]])]
        unsupported = [c for c in cited if c not in kept]                         # noise, not signal
        d["claims"] = kept
        notes = []

        if d["signal_found"] and not kept and not rejected:
            d["signal_found"] = False               # a signal with no clear evidence is not a signal
            notes.append("no claim matched a clear change in the evidence, so no signal is reported")
        own_causes = self.config.get("own_causes", {})
        if d["cause_in_my_department"] or d["suspected_cause"] in own_causes:
            needed = own_causes.get(d["suspected_cause"], [])
            if not any(c["metric"] in needed for c in kept):
                notes.append(f"blamed {d['suspected_cause']} in this department without evidence on "
                             f"{needed or 'any of its causes'}; withdrawn")
                d["suspected_cause"], d["cause_in_my_department"] = "unknown", False
        if not kept:
            d["suspected_cause"] = "unknown" if d["cause_in_my_department"] else d["suspected_cause"]

        flags = outgoing_violations(json.dumps(d))
        if flags:                                   # never let personal data leave the agent
            d["summary"] = "[withheld by outgoing privacy check]"
            d["claims"] = [c for c in kept if not outgoing_violations(json.dumps(c))]
        return {"diagnosis": d, "rejected_claims": rejected, "unsupported_claims": unsupported,
                "checks": notes, "privacy_flags": flags}

    # ------------------------------------------------------------------ entry point
    async def investigate_incident(self, incident: Incident) -> dict:
        self._incident = incident
        start = time.monotonic()
        calls_before, tokens_before = self.llm.stats.calls, self.llm.stats.total_tokens
        async with Client(mcp_target(self.config)) as client:
            self._client = client
            listed = (await client.list_tools()).tools
            self._tools = [{"type": "function", "function": {
                "name": t.name, "description": t.description or "", "parameters": t.input_schema}}
                for t in listed]
            state = await self.graph.ainvoke({}, {"recursion_limit": 40})
        self._client = None
        return {
            "dept": self.dept,
            "investigation_id": incident.investigation_id,
            "diagnosis": state["diagnosis"],
            "plan": state.get("plan", ""),
            "tool_log": [{"tool": e["tool"], "args": e["args"], "evidence_id": e.get("evidence_id"),
                          "error": e["result"].get("error") if isinstance(e["result"], dict) else None}
                         for e in state["tool_log"]],
            "rejected_claims": state.get("rejected_claims", []),
            "unsupported_claims": state.get("unsupported_claims", []),
            "checks": state.get("checks", []),
            "privacy_flags": state.get("privacy_flags", []),
            "llm_calls": self.llm.stats.calls - calls_before,
            "tokens": self.llm.stats.total_tokens - tokens_before,
            "seconds": round(time.monotonic() - start, 1),
        }
