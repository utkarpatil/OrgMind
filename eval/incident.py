"""Turns company KPIs into an incident alert, the way a monitoring system would.

It watches company profit only, never the cause:
  1. Trigger: the first day whose next 7 days average below 85% of the previous 14 days.
  2. Onset:  a local step fit (least squares, over the 2 weeks either side) picks the exact
             day the level changed, so a big fault caught early in the 7-day window is
             dated correctly rather than a few days too soon.

Calibration (tests/test_incident.py): across 20 seeds x every fault variant, 99% of faults
are caught with an onset within days 38-50 of a day-40 fault; about 4% of healthy 60-day
runs raise a false alarm, to which a department agent can rightly answer "no signal".
"""
from __future__ import annotations

from typing import List, Optional

from agents.agent import Incident

BASELINE_DAYS = 14
WINDOW_DAYS = 7
DROP_THRESHOLD = 0.85
LOOKBACK_DAYS = 10
MIN_BEFORE = 7            # never date an onset so early that there is no baseline to compare


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs)


def _sse(xs: List[float]) -> float:
    m = _mean(xs)
    return sum((x - m) ** 2 for x in xs)


def find_onset(series: List[float]) -> Optional[int]:
    for day in range(BASELINE_DAYS, len(series) - WINDOW_DAYS + 1):
        before = _mean(series[day - BASELINE_DAYS:day])
        if before > 0 and _mean(series[day:day + WINDOW_DAYS]) < DROP_THRESHOLD * before:
            # A mild fault may only trip the trigger days after it began, so the exact onset
            # is searched for up to LOOKBACK_DAYS before the trigger day as well as after it.
            first = max(MIN_BEFORE, day - LOOKBACK_DAYS)
            lo, hi = max(0, first - BASELINE_DAYS), min(len(series), day + BASELINE_DAYS)
            return min(range(first, day + WINDOW_DAYS),
                       key=lambda t: _sse(series[lo:t]) + _sse(series[t:hi]))
    return None


def detect_incident(kpis: List[dict]) -> Optional[Incident]:
    profit = [k["profit"] for k in kpis]
    onset = find_onset(profit)
    if onset is None:
        return None
    n = len(profit)
    baseline, current = (onset - BASELINE_DAYS, onset - 1), (onset, n - 1)
    before, after = _mean(profit[baseline[0]:onset]), _mean(profit[onset:])
    text = (f"Company profit averaged ${after:,.0f}/day over days {current[0]}-{current[1]}, "
            f"down {(1 - after / before) * 100:.0f}% from ${before:,.0f}/day over days "
            f"{baseline[0]}-{baseline[1]}. Find out what is driving it.")
    return Incident(text=text, baseline=baseline, current=current)
