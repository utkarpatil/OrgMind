"""Turns company KPIs into an incident alert, the way a monitoring system would.

It watches company profit only, never the cause: it finds the first day on which profit
drops well below its trailing two-week average and stays there, and describes that drop.
"""
from __future__ import annotations

from typing import List, Optional

from agents.agent import Incident

TRAILING_DAYS = 14
CONFIRM_DAYS = 3
DROP_THRESHOLD = 0.75     # alert when profit falls below 75% of its trailing average


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs)


def detect_incident(kpis: List[dict], min_current_days: int = 5) -> Optional[Incident]:
    profit = [k["profit"] for k in kpis]
    n = len(profit)
    for day in range(TRAILING_DAYS, n - min_current_days + 1):
        trailing = _mean(profit[day - TRAILING_DAYS:day])
        if trailing <= 0:
            continue
        if _mean(profit[day:day + CONFIRM_DAYS]) < DROP_THRESHOLD * trailing:
            baseline, current = (day - TRAILING_DAYS, day - 1), (day, n - 1)
            before, after = _mean(profit[baseline[0]:baseline[1] + 1]), _mean(profit[current[0]:])
            text = (f"Company profit averaged ${after:,.0f}/day over days {current[0]}-{current[1]}, "
                    f"down {(1 - after / before) * 100:.0f}% from ${before:,.0f}/day over days "
                    f"{baseline[0]}-{baseline[1]}. Find out what is driving it.")
            return Incident(text=text, baseline=baseline, current=current)
    return None
