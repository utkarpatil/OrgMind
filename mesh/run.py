"""Run one incident through the whole mesh and score it.

    python -m mesh.run --fault campaign_paused --seed 7
    python -m mesh.run --fault staff_quit --split test --learn demo

Fixes are approved automatically here; in the war room a person decides.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Optional

from common import env
from eval.incident import detect_incident
from learning.learner import Learner
from llm.client import LLM
from sim.engine import rng_for
from sim.faults import FAULTS
from sim.world import CHECK_DAYS, SETTLE_DAYS, World, check_recovery, mean_profit

from .investigation import Investigation
from .registry import Registry
from .store import Store


def quiet_logs() -> None:
    for noisy in ("httpx", "httpx2", "mcp", "openai", "a2a"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def solve(world: World, registry: Registry, space: str, learner: Optional[Learner] = None,
                store: Optional[Store] = None, listener=None) -> Optional[dict]:
    """Detect, diagnose, fix and verify, approving every proposal. None if no alert was raised."""
    incident = detect_incident(world.kpis)
    if incident is None:
        return None
    world.sync()
    profit = (mean_profit(world.kpis, *incident.baseline), mean_profit(world.kpis, *incident.current))
    inv = Investigation(registry, incident, profit, space, learner, store, listener)
    first = proposal = await inv.start()
    outcome = None
    while proposal is not None:
        await inv.decided(True)
        fix = world.apply_fix(proposal.action, proposal.target)
        world.advance(SETTLE_DAYS + CHECK_DAYS)
        recovery = check_recovery(world.kpis, incident.baseline, (incident.current[0], fix.day - 1), fix.day)
        if recovery["recovered"]:
            outcome = await inv.finish(recovery, proposal.cause)
            break
        world.rollback(fix)
        proposal = await inv.reopen(recovery)
    return {"investigation_id": inv.id, "first": first.as_dict(), "health": inv.health, "woken": inv.woken,
            "ranked": inv_first_ranking(inv), "outcome": outcome, "failed": inv.failed,
            "asked": inv.totals.asked, "totals": inv.totals.__dict__,
            "recovery_days": world.day - incident.current[1] - 1,
            "replies": {n: r.model_dump(mode="json") for n, r in inv.replies.items()}}


def inv_first_ranking(inv: Investigation) -> list:
    """The final ranking with failed causes put back in the order they were tried."""
    return inv.failed + [c for c, _ in inv.board.ranked() if c not in inv.failed]


async def main_async(args) -> int:
    fault = FAULTS[args.fault].sample(rng_for(args.seed, "variant"), args.split, 40)
    world = World(args.seed, fault)
    world.advance(60)
    registry = Registry()
    await registry.join_departments(LLM)
    store = Store()

    async def show(kind, actor, p):
        line = {
            "incident": lambda: f"profit ${p['profit_before']:,.0f} -> ${p['profit_now']:,.0f}/day since day {p['current'][0]}",
            "health": lambda: "unusual" if p["unusual"] else "normal",
            "router": lambda: f"woken: {', '.join(p['woken'])}; sleeping: {', '.join(p['sleeping']) or 'nobody'}",
            "ask": lambda: f"-> {p['to']}: {p['reason']}",
            "reply": lambda: (", ".join(f"{c['metric']} ({c['segment']}) {c['direction']}" for c in p["claims"])
                              or "no signal in my data") + (" [from memory]" if p["used_memory"] else ""),
            "board": lambda: ", ".join(f"{h['cause']} {h['confidence']:.0%}" for h in p["hypotheses"][:3]),
            "playbook": lambda: f"seen before: suggests {p['suggests']}",
            "proposal": lambda: f"{p['description']} ({p['target'] or 'everywhere'}), {p['confidence']:.0%} sure of {p['cause']}",
            "recovery": lambda: f"profit after the fix ${p['after']:,}/day, needed ${p['expected_at_least']:,}: "
                                + ("recovered" if p["recovered"] else "NOT recovered"),
            "replay": lambda: "credit " + ", ".join(f"{n} {c['credit']:+.2f}" for n, c in p["credits"].items())
                              + f"; would have been enough: {', '.join(p['smallest_team'])}",
            "closed": lambda: f"cause {p['cause']}; {p['llm_calls']} model calls, {p['tokens']} tokens, {p['model_seconds']}s of model time",
        }.get(kind, lambda: str(p))()
        print(f"{kind:10} {actor:10} {line}", flush=True)

    learner = Learner(args.learn, store.conn) if args.learn else None
    result = await solve(world, registry, args.learn or "manual", learner, store, show)
    await registry.close()
    if result is None:
        print("No alert: profit did not drop enough.")
        return 1
    print(f"\nTruth: {fault.type} {fault.params()} -> {fault.root_node}. "
          f"First answer {'correct' if result['first']['cause'] == fault.root_node else 'WRONG'}.")
    return 0


def main() -> int:
    env.load_env()
    quiet_logs()
    ap = argparse.ArgumentParser(prog="python -m mesh.run", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fault", choices=list(FAULTS), required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--split", choices=["train", "test"], default="train")
    ap.add_argument("--learn", metavar="SPACE", help="turn learning on, in this named space")
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
