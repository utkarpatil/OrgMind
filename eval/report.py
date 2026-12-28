"""Turns benchmark runs into numbers with 95% bootstrap intervals."""
from __future__ import annotations

import json
import random
from typing import Callable, Dict, List, Optional

from common.env import ROOT

METRICS = {
    "root_cause_correct": ("Root cause right first time", lambda r: float(r["correct"])),
    "top3": ("Right cause in top 3", lambda r: float(r["top3"])),
    "resolved": ("Company recovered", lambda r: float(r["resolved"])),
    "fixes_tried": ("Fixes tried", lambda r: r["fixes_tried"]),
    "model_seconds": ("Model time per incident (s)", lambda r: r["model_seconds"]),
    "llm_calls": ("Model calls", lambda r: r["llm_calls"]),
    "tokens": ("Tokens", lambda r: r["tokens"]),
    "agents_asked": ("Agents taking part", lambda r: len(r["asked"])),
    "unneeded": ("Agents asked with nothing to add", lambda r: r["unneeded"]),
    "leaks": ("Planted secrets leaked", lambda r: r["leaks"]),
}
RESAMPLES = 2000


def mean(xs: List[float]) -> float:
    return sum(xs) / len(xs)


def interval(values: List[float]) -> List[float]:
    rng = random.Random(0)
    means = sorted(mean(rng.choices(values, k=len(values))) for _ in range(RESAMPLES))
    return [means[int(0.025 * RESAMPLES)], means[int(0.975 * RESAMPLES) - 1]]


def load(name: str) -> List[dict]:
    path = ROOT / "runs" / "bench" / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def paired(rows: List[dict], a: str, b: str, value: Callable[[dict], float]) -> Optional[dict]:
    """b minus a on the very same incidents: a much sharper comparison than two averages."""
    by = {(r["setup"], r["index"]): r for r in rows}
    diffs = [value(by[(b, i)]) - value(by[(a, i)]) for s, i in by if s == a and (b, i) in by]
    return {"mean": mean(diffs), "ci": interval(diffs), "n": len(diffs)} if diffs else None


def summarize(name: str) -> dict:
    rows = load(name)
    seen = [r for r in rows if r["detected"]]
    out: Dict = {"name": name, "runs": len(rows), "setups": {}, "paired": {}, "curve": []}
    for setup in dict.fromkeys(r["setup"] for r in rows):
        out["setups"][setup] = {}
        for split in ("train", "test"):
            part = [r for r in seen if r["setup"] == setup and r["split"] == split]
            if part:
                out["setups"][setup][split] = {"n": len(part), **{
                    k: {"mean": mean([f(r) for r in part]), "ci": interval([f(r) for r in part])}
                    for k, (_, f) in METRICS.items()}}
    for split in ("train", "test"):
        part = [r for r in seen if r["split"] == split]
        out["paired"][split] = {k: paired(part, "mesh_off", "mesh_on", METRICS[k][1])
                                for k in ("root_cause_correct", "model_seconds", "llm_calls", "tokens")}
    for split in ("train", "test"):              # one point per round of all six faults
        for cycle in sorted({r["cycle"] for r in seen if r["split"] == split}):
            point = {"split": split, "round": cycle + 1}
            for setup in out["setups"]:
                part = [r for r in seen if (r["setup"], r["split"], r["cycle"]) == (setup, split, cycle)]
                if part:
                    point[setup] = {"correct": mean([float(r["correct"]) for r in part]),
                                    "model_seconds": mean([r["model_seconds"] for r in part])}
            out["curve"].append(point)
    first = next(iter(out["setups"]), None)
    alerts = [r for r in rows if r["setup"] == first]
    out["incidents"] = len(alerts)
    out["missed_alerts"] = sum(not r["detected"] for r in alerts)
    return out


def save(name: str) -> str:
    path = ROOT / "eval" / "results" / "benchmark.json"
    path.write_text(json.dumps(summarize(name), indent=1) + "\n")
    return str(path.relative_to(ROOT))


def print_report(name: str) -> None:
    s = summarize(name)
    if not s["runs"]:
        print("no runs yet")
        return
    print(f"\n{s['runs']} runs, {s['incidents']} incidents, {s['missed_alerts']} of them raised no alert")
    for split, title in (("train", "While learning"), ("test", "Unseen variants, learning frozen")):
        have = [k for k in s["setups"] if split in s["setups"][k]]
        if not have:
            continue
        print(f"\n{title}\n{'':34}" + "".join(f"{k + ' (n=' + str(s['setups'][k][split]['n']) + ')':>26}" for k in have))
        for k, (label, _) in METRICS.items():
            cells = []
            for setup in have:
                m = s["setups"][setup][split][k]
                pct = k in ("root_cause_correct", "top3", "resolved")
                fmt = (lambda v: f"{v:.0%}") if pct else (lambda v: f"{v:,.0f}" if v >= 100 else f"{v:.1f}")
                cells.append(f"{fmt(m['mean'])} [{fmt(m['ci'][0])}, {fmt(m['ci'][1])}]")
            print(f"{label:34}" + "".join(f"{c:>26}" for c in cells))
        for k, d in s["paired"][split].items():
            if d:
                print(f"  learning on minus off, {k}: {d['mean']:+.2f} [{d['ci'][0]:+.2f}, {d['ci'][1]:+.2f}] over {d['n']} incidents")
