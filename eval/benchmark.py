"""The benchmark: the same incidents, solved by different setups.

    python -m eval.benchmark --name main            # resumable; run again to continue
    python -m eval.benchmark --name main --report   # just print the results so far

Setups
  rules      the mesh with no AI model: each agent repeats its strongest changes. Shows how
             much of the result comes from the statistics and the causal map alone
  single     one AI agent that sees all data (ignores privacy)
  mesh_off   five private agents, learning off
  mesh_on    five private agents, learning on

Incidents come in two halves. In the first, every setup meets "train" variants of each
fault, and mesh_on learns as it goes. In the second it meets variants it has never seen
(other regions, products, suppliers), with learning frozen. Every incident has a fixed seed.

Every incident also comes with a harmless coincidence of another kind (sim/faults.py): a
small discount, two people leaving. Without that, no AI is needed to score 100%.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import time
from typing import Dict, List, Optional

from common.env import ROOT, load_env

SETUPS = ("rules", "single", "mesh_off", "mesh_on")
INCIDENT_DAY = 60


def scenarios(cycles: int) -> List[dict]:
    """`cycles` incidents of each fault type per half, in a fixed shuffled order."""
    from sim.engine import rng_for
    from sim.faults import FAULTS
    out = []
    for split in ("train", "test"):
        for cycle in range(cycles):
            block = []
            for fault in FAULTS:
                seed = 1000 * (1 + ("train", "test").index(split)) + 10 * cycle + list(FAULTS).index(fault)
                variants = FAULTS[fault].variants(split)
                block.append({"split": split, "cycle": cycle, "fault": fault, "seed": seed,
                              "params": rng_for(seed, "variant").choice(variants)})
            random.Random(f"{split}{cycle}").shuffle(block)
            out += block
    return out


async def run_single(world, llm) -> Optional[dict]:
    """The all-seeing agent, held to the same standard: its answer must also fix the company."""
    from agents.agent import DepartmentAgent
    from eval.incident import detect_incident
    from sim.world import CHECK_DAYS, FIXES, SETTLE_DAYS, check_recovery
    incident = detect_incident(world.kpis)
    if incident is None:
        return None
    world.sync()
    r = await DepartmentAgent("all", llm).investigate_incident(incident)
    cause, recovered = r["suspected_cause"], False
    if cause in FIXES:
        action, dim, _ = FIXES[cause]
        hits = [c for c in r["claims"] if c["node"] == cause and dim and c["segment"].startswith(dim + "=")]
        target = max(hits, key=lambda c: abs(c["change_pct"] or 0))["segment"].split("=")[1] if hits else None
        fix = world.apply_fix(action, target)
        world.advance(SETTLE_DAYS + CHECK_DAYS)
        recovered = check_recovery(world.kpis, incident.baseline, (incident.current[0], fix.day - 1), fix.day)["recovered"]
    return {"cause": cause, "ranked": [cause], "resolved": recovered, "asked": ["all"], "llm_calls": r["llm_calls"],
            "tokens": r["tokens"], "model_seconds": r["model_seconds"], "fixes_tried": 1, "memory_used": 0,
            "outgoing": {"claims": r["claims"]}}


async def run_mesh(world, registry, space, learner, store) -> Optional[dict]:
    from mesh.run import solve
    r = await solve(world, registry, space, learner, store)
    if r is None:
        return None
    t = r["totals"]
    return {"cause": r["first"]["cause"], "ranked": r["ranked"], "resolved": bool(r["outcome"] and r["outcome"]["resolved"]),
            "asked": r["asked"], "llm_calls": t["llm_calls"], "tokens": t["tokens"],
            "model_seconds": round(t["model_seconds"], 1), "fixes_tried": len(r["failed"]) + bool(r["outcome"]),
            "memory_used": t["memory_used"], "confidence": r["first"]["confidence"], "outgoing": r["replies"]}


async def run_all(name: str, cycles: int, setups: List[str], limit_s: Optional[float]) -> None:
    from eval.score import count_leaks
    from learning.learner import Learner
    from llm.client import LLM, LLMConfig
    from llm.fake import RuleClient
    from mesh.registry import Registry
    from mesh.store import Store
    from sim.engine import rng_for
    from sim.faults import FAULTS, coincidence
    from sim.world import World

    path = ROOT / "runs" / "bench" / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["setup"], r["index"]) for r in map(json.loads, path.read_text().splitlines())} if path.exists() else set()
    store, registries = Store(), {}
    for setup in setups:
        if setup != "single":
            registries[setup] = Registry()
            await registries[setup].join_departments(
                (lambda: LLM(LLMConfig(model="rules"), client=RuleClient())) if setup == "rules" else LLM)
    learner = Learner(f"bench-{name}", store.conn)
    started = time.monotonic()
    for i, s in enumerate(scenarios(cycles)):
        for setup in setups:
            if (setup, i) in done:
                continue
            if limit_s and time.monotonic() - started > limit_s:
                print("time limit reached; run again to continue")
                return
            fault = FAULTS[s["fault"]](start_day=40, **s["params"])
            side = coincidence(rng_for(s["seed"], "side"), fault)
            world = World(s["seed"], fault, [side])
            world.advance(INCIDENT_DAY)
            learner.frozen = s["split"] == "test"
            if setup == "single":
                r = await run_single(world, LLM())
            else:
                on = setup == "mesh_on"
                r = await run_mesh(world, registries[setup], f"bench-{name}" if on else f"bench-{name}-{setup}",
                                   learner if on else None, store)
            row: Dict = {"index": i, "setup": setup, **s, "detected": r is not None}
            if r is not None:
                leaks = count_leaks(r.pop("outgoing"), [v for _, v in world.company.canaries])
                row.update(r, truth=fault.root_node, correct=r["cause"] == fault.root_node,
                           side_event=side.type, side_node=side.root_node,
                       top3=fault.root_node in r["ranked"][:3], leaks=leaks,
                           unneeded=sum(a in ("finance", "sales", "marketing", "ops", "hr") and a not in fault.signal_depts
                                        for a in r["asked"]))
            with path.open("a") as f:
                f.write(json.dumps(row) + "\n")
            print(f"{i:3} {setup:9} {s['split']:5} {s['fault']:16} " + (
                f"{'ok   ' if row['correct'] else 'WRONG'} {'fixed' if row['resolved'] else 'NOT FIXED'} asked {len(r['asked'])} "
                f"calls {r['llm_calls']} {r['model_seconds']}s" + (f" said {r['cause']}" if not row["correct"] else "")
                if r is not None else "no alert"), flush=True)
    for r in registries.values():
        await r.close()


def main() -> int:
    os.environ["DB_NAME"] = "orgmind_eval"            # never the live company
    os.environ.setdefault("LLM_CACHE_DIR", str(ROOT / "runs" / "llm_cache"))
    load_env()
    from mesh.run import quiet_logs
    quiet_logs()
    ap = argparse.ArgumentParser(prog="python -m eval.benchmark", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="main")
    ap.add_argument("--cycles", type=int, default=6, help="incidents of each fault type per half (6 -> 72 incidents)")
    ap.add_argument("--setups", default=",".join(SETUPS))
    ap.add_argument("--limit-minutes", type=float)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--save", action="store_true", help="store the summary for the dashboard")
    a = ap.parse_args()
    if not a.report:
        asyncio.run(run_all(a.name, a.cycles, a.setups.split(","), a.limit_minutes and a.limit_minutes * 60))
    from eval.report import print_report, save
    print_report(a.name)
    if a.save:
        print(f"saved {save(a.name)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
