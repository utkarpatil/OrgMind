"""Run one department agent on one simulated incident and score it.

    python -m eval.run_agent --fault pricing_bug --seed 7
    python -m eval.run_agent --fault campaign_paused --seed 3 --split test
    python -m eval.run_agent --replay runs/<investigation_id>/tape.jsonl ...same args...

Each run is saved to runs/<investigation_id>/: result.json (diagnosis, tool log, score) and
tape.jsonl (every model reply and tool result, for exact replay).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

from agents.agent import DepartmentAgent
from common.env import ROOT
from eval.incident import detect_incident
from eval.score import load_answer, load_canaries, score_single_agent
from llm.client import LLM
from llm.tape import Tape
from sim.db import connect_sim_writer, write_result
from sim.engine import rng_for, run
from sim.faults import FAULTS


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.run_agent", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dept", default="sales")
    ap.add_argument("--fault", choices=list(FAULTS), required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--split", choices=["train", "test"], default="train")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--fault-day", type=int, default=40)
    ap.add_argument("--replay", type=Path, help="replay a recorded tape instead of calling the model")
    args = ap.parse_args(argv)
    for noisy in ("httpx", "httpx2", "mcp", "openai"):     # one log line per request is too much
        logging.getLogger(noisy).setLevel(logging.WARNING)

    fault = FAULTS[args.fault].sample(rng_for(args.seed, "variant"), args.split, args.fault_day)
    sim = run(args.seed, args.days, fault)
    with connect_sim_writer() as conn:
        write_result(conn, sim)
    incident = detect_incident(sim.kpis)
    if incident is None:
        print("No incident detected: profit did not drop enough to raise an alert.")
        return 1
    if args.replay:
        incident.investigation_id = args.replay.parent.name
    out_dir = ROOT / "runs" / incident.investigation_id
    tape = Tape(args.replay, "replay") if args.replay else Tape(out_dir / "tape.jsonl", "record")
    llm = LLM(tape=tape)

    print(f"Incident {incident.investigation_id}: {incident.text}")
    print(f"Running the {args.dept} agent with {llm.config.model} ...")
    result = asyncio.run(DepartmentAgent(args.dept, llm, tape).investigate_incident(incident))
    answer = load_answer(sim.answer["scenario_id"])
    score = score_single_agent(result, answer, load_canaries())

    d = result["diagnosis"]
    print(f"\nPlan: {result['plan']}")
    print("Tools: " + ", ".join(f"{t['tool']}" + (f" (error: {t['error'][:60]})" if t["error"] else "")
                                for t in result["tool_log"]))
    print(f"\nDiagnosis: signal_found={d['signal_found']}  suspected_cause={d['suspected_cause']}  "
          f"in_my_dept={d['cause_in_my_department']}  confidence={d['confidence']}")
    for c in d["claims"]:
        print(f"  claim: {c['metric']} {c['segment']} {c['change_pct']}% ({c['period']}) "
              f"conf {c['confidence']} [{c['evidence_id']}]")
    print(f"  summary: {d['summary']}")
    print(f"\nAnswer key: {answer['fault_type']} {answer['params']} -> {answer['root_node']}")
    print("Score: " + ", ".join(f"{k}={v}" for k, v in score.items()))

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(
        {"args": {k: str(v) for k, v in vars(args).items()}, "incident": incident.__dict__,
         "result": result, "score": score, "scenario_id": sim.answer["scenario_id"]}, indent=2, default=str))
    print(f"\nSaved to {out_dir.relative_to(ROOT)}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
