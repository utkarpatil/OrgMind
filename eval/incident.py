"""Turns company KPIs into an incident alert, the way a monitoring system would.

It watches company profit only, never the cause:
  1. Trigger: the first day whose next 7 days average below 85% of the previous 14 days.
  2. Onset:  of the days around every trigger, the one that best splits the series into a
             before and an after (least squares), so a random dip earlier on, or a big fault
             seen early in the 7-day window, does not shift the date.

Calibration (tests/test_incident.py): over 24 seeds x every fault variant, with a harmless
coincidence added, 98% of faults raise an alert, all dated within days 37-50 of a day-40
fault. None of 24 healthy runs raised a false alarm.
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
    """Every trigger day offers the days around it as possible onsets (a mild fault may only
    trip the trigger days after it began). The onset is the one that best splits the whole
    series into a before and an after, so an earlier random dip cannot claim the incident."""
    candidates = set()
    for day in range(BASELINE_DAYS, len(series) - WINDOW_DAYS + 1):
        before = _mean(series[day - BASELINE_DAYS:day])
        if before > 0 and _mean(series[day:day + WINDOW_DAYS]) < DROP_THRESHOLD * before:
            candidates |= set(range(max(MIN_BEFORE, day - LOOKBACK_DAYS), day + WINDOW_DAYS))
    if not candidates:
        return None
    return min(sorted(candidates), key=lambda t: _sse(series[:t]) + _sse(series[t:]))


def detect_incident(kpis: List[dict], since: int = 0) -> Optional[Incident]:
    """since: ignore days before this one (used after a previous incident was settled)."""
    profit = [k["profit"] for k in kpis]
    onset = find_onset(profit[since:])
    if onset is None:
        return None
    onset += since
    n = len(profit)
    baseline, current = (max(since, onset - BASELINE_DAYS), onset - 1), (onset, n - 1)
    before, after = _mean(profit[baseline[0]:onset]), _mean(profit[onset:])
    text = (f"Company profit averaged ${after:,.0f}/day over days {current[0]}-{current[1]}, "
            f"down {(1 - after / before) * 100:.0f}% from ${before:,.0f}/day over days "
            f"{baseline[0]}-{baseline[1]}. Find out what is driving it.")
    return Incident(text=text, baseline=baseline, current=current)
