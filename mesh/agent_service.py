"""One department agent as an A2A service.

    python -m mesh.agent_service sales

Serves an Agent Card at /.well-known/agent-card.json and A2A over JSON-RPC at /. Requests
must be one of the typed forms in mesh/messages.py; anything else, including free text, is
rejected without reaching the model. Over the network, callers also need this
agent's own token (<DEPT>_A2A_TOKEN). Only the coordinator holds all five, so nobody else, not
even another department's agent, can send it work or feed its memory false lessons.
"""
from __future__ import annotations

import argparse
import logging
import os
from collections import OrderedDict

from a2a.helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_message
from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from pydantic import ValidationError
from starlette.applications import Starlette

from agents.agent import DEPARTMENTS, DepartmentAgent
from agents.schemas import outgoing_violations
from common import env
from llm.client import LLM
from mcp_servers.http import BearerGate
from sim.causal_map import NODES, root_candidates

from .messages import REQUEST, FeedbackReply, FeedbackRequest, HealthReply, HealthRequest, InvestigateReply

log = logging.getLogger(__name__)
PORTS = {d: 8201 + i for i, d in enumerate(DEPARTMENTS)}
SKILLS = {
    "health_check": "Plain SQL check, no AI: does this department's data look unusual?",
    "investigate": "Investigate an incident in this department's own data; reply with typed claims",
    "feedback": "Remember how a finished case turned out",
}


def build_card(name: str, description: str, url: str, skills: dict, tags: list) -> AgentCard:
    return AgentCard(
        name=name, description=description, version="1.0.0",
        supported_interfaces=[AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=True),
        default_input_modes=["application/json"], default_output_modes=["application/json"],
        skills=[AgentSkill(id=k, name=k.replace("_", " "), description=v, tags=tags) for k, v in skills.items()])


class TypedExecutor(AgentExecutor):
    """Validates the request, hands it to `handle`, and checks the reply on the way out."""

    def __init__(self, handle):
        self.handle = handle

    async def execute(self, context, event_queue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        if context.current_task is None:
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        await updater.start_work()
        try:
            [data] = get_data_parts(context.message.parts)
            request = REQUEST.validate_python(data)
        except (ValidationError, ValueError):
            await updater.reject(new_text_message("Only typed requests are accepted."))
            return
        try:
            reply = await self.handle(request)
            if outgoing_violations(reply.model_dump_json(exclude={"tokens"})):
                raise PermissionError("reply blocked by the outgoing privacy check")
        except Exception:
            log.exception("agent task failed")             # details stay in this department's own log
            await updater.failed(new_text_message("The agent could not complete this task."))
            return
        await updater.add_artifact([new_data_part(reply.model_dump())], name=request.skill)
        await updater.complete()

    async def cancel(self, context, event_queue) -> None:
        raise NotImplementedError("tasks are short; cancel is not supported")


class DepartmentService:
    def __init__(self, dept: str, llm: LLM | None = None):
        self.dept = dept
        self.agent = DepartmentAgent(dept, llm or LLM())
        self._signatures: OrderedDict = OrderedDict()      # what each recent case looked like here

    async def handle(self, request):
        if isinstance(request, HealthRequest):
            return HealthReply(**await self.agent.health_check(request.incident.incident()))
        if isinstance(request, FeedbackRequest):
            signature = self._signatures.get(request.investigation_id)
            if not signature or not any(signature):
                return FeedbackReply(stored=False)
            await self.agent.remember(request.investigation_id, request.space, signature,
                                      request.cause, request.helpful)
            return FeedbackReply(stored=True)
        r = await self.agent.investigate_incident(request.incident.incident(), request.context, request.space)
        self._signatures[r["investigation_id"]] = r["signature"]
        while len(self._signatures) > 50:
            self._signatures.popitem(last=False)
        nodes = list(NODES)
        moved = {nodes[i // 2] for i, x in enumerate(r["signature"]) if x}
        return InvestigateReply(
            signal_found=r["signal_found"], suspected_cause=r["suspected_cause"], confidence=r["confidence"],
            claims=r["claims"],
            ruled_out=[n for n in root_candidates() if NODES[n][0] == self.dept and n not in moved],
            used_memory=bool(r["recalled"]), tools_used=[t["tool"] for t in r["tool_log"]],
            llm_calls=r["llm_calls"], tokens=r["tokens"], model_seconds=r["model_seconds"])

    def app(self, url: str) -> Starlette:
        name = self.agent.config["display_name"]
        card = build_card(f"{name} agent", f"Investigates incidents in {name} data. Shares typed claims only.",
                          url, SKILLS, [self.dept])
        return a2a_app(card, self.handle)


def a2a_app(card: AgentCard, handle) -> Starlette:
    handler = DefaultRequestHandler(agent_executor=TypedExecutor(handle), task_store=InMemoryTaskStore(),
                                    agent_card=card)
    return Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, "/")])


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dept", choices=DEPARTMENTS)
    ap.add_argument("--host", default=os.environ.get("AGENT_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--public-url", default=os.environ.get("AGENT_PUBLIC_URL"))
    a = ap.parse_args()
    port = a.port or PORTS[a.dept]
    app = DepartmentService(a.dept).app(a.public_url or f"http://127.0.0.1:{port}/")
    uvicorn.run(BearerGate(app, env.require(f"{a.dept.upper()}_A2A_TOKEN")), host=a.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
