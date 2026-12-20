"""Command line: simulate the company, optionally inject a fault, and load it into Postgres.

Examples:
    python -m sim.run --list-faults
    python -m sim.run --seed 7 --fault campaign_paused
    python -m sim.run --seed 7 --fault staff_quit --split test --fix-day 48
    python -m sim.run --no-db --fault ad_fraud          # simulate only, print the summary
"""
from __future__ import annotations

import argparse
import sys

from .engine import rng_for, run
from .faults import FAULTS

SUMMARY_KPIS = ("revenue", "refunds", "costs", "profit", "orders_placed", "orders_cancelled",
                "units_shipped", "backlog_units", "marketing_spend", "headcount")


def mean(kpis, key, start, end):
    rows = kpis[start:end]
    return sum(r[key] for r in rows) / len(rows) if rows else float("nan")


def print_summary(result, fault_day, fix_day) -> None:
    k, n = result.kpis, result.n_days
    if result.answer["fault_type"] == "none":
        print(f"\nDaily averages over {n} days")
        for key in SUMMARY_KPIS:
            print(f"  {key:18s} {mean(k, key, 0, n):>11,.1f}")
        return
    before = (max(0, fault_day - 14), fault_day)
    during = (fault_day + 3, fix_day if fix_day is not None else n)
    print(f"\nDaily averages: before the fault (days {before[0]}-{before[1] - 1}) "
          f"vs during it (days {during[0]}-{during[1] - 1})")
    print(f"  {'':18s} {'before':>11s} {'during':>11s} {'change':>8s}")
    for key in SUMMARY_KPIS:
        b, d = mean(k, key, *before), mean(k, key, *during)
        change = f"{(d / b - 1) * 100:+7.0f}%" if b else "      -"
        print(f"  {key:18s} {b:>11,.1f} {d:>11,.1f} {change}")
    if fix_day is not None:
        print(f"  profit after the fix (days {fix_day + 3}-{n - 1}): "
              f"{mean(k, 'profit', fix_day + 3, n):,.1f}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sim.run", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--fault", choices=["none", *FAULTS], default="none")
    ap.add_argument("--fault-day", type=int, default=40)
    ap.add_argument("--fix-day", type=int, default=None)
    ap.add_argument("--split", choices=["train", "test"], default="train",
                    help="which set of fault variants to draw from")
    ap.add_argument("--no-db", action="store_true", help="do not write to Postgres")
    ap.add_argument("--hide-answer", action="store_true", help="do not print the answer key")
    ap.add_argument("--list-faults", action="store_true")
    args = ap.parse_args(argv)

    if args.list_faults:
        for name, cls in FAULTS.items():
            print(f"{name:16s} {cls.description}")
            for split in ("train", "test"):
                print(f"{'':18s}{split:5s} variants: {cls.variants(split)}")
        return 0

    if not 0 < args.fault_day < args.days:
        ap.error("--fault-day must be inside the simulated days")
    if args.fix_day is not None and not args.fault_day < args.fix_day < args.days:
        ap.error("--fix-day must come after --fault-day and before the last day")

    fault = None
    if args.fault != "none":
        fault = FAULTS[args.fault].sample(rng_for(args.seed, "variant"), args.split,
                                          args.fault_day, args.fix_day)
    result = run(args.seed, args.days, fault)

    a = result.answer
    print(f"Simulated {args.days} days, seed {args.seed}, scenario {a['scenario_id']}")
    if not args.hide_answer and fault is not None:
        print(f"Answer key: {a['fault_type']} {a['params']} on day {a['fault_day']}"
              f" -> root {a['root_node']} ({a['root_dept']}), fix: {a['fix_action']}")
    print_summary(result, args.fault_day, args.fix_day)

    if not args.no_db:
        from .db import connect_sim_writer, write_result
        with connect_sim_writer() as conn:
            write_result(conn, result)
        rows = sum(len(v) for v in result.tables.values())
        print(f"\nLoaded {rows:,} rows into Postgres.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
