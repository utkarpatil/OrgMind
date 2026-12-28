"""The running company: advance days, break it, apply fixes, undo them.

A fix is only an action and a target, chosen by the agents. The world never says whether it
was right. If it matches what is actually broken, the company starts to heal; if not,
nothing improves, and the recovery check finds that out from the numbers alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from .db import connect_sim_writer, write_result
from .engine import Company, SimResult
from .faults import FAULTS, Fault, NoFault

# root cause -> (what to do, which kind of segment it is aimed at, how a person would say it)
FIXES = {
    "marketing.campaign_active": ("resume_campaign", "region", "Restart the paused ad campaigns"),
    "marketing.click_fraud": ("block_fraudulent_traffic", "region", "Block the bot traffic on ads"),
    "sales.unit_price": ("restore_price_list", "product", "Restore the correct price list"),
    "finance.payment_success_rate": ("fail_over_payment_gateway", "method", "Switch to the backup payment gateway"),
    "ops.supplier_lead_time": ("expedite_with_backup_supplier", "supplier", "Expedite with a backup supplier"),
    "hr.warehouse_headcount": ("hire_temporary_staff", None, "Hire warehouse staff, plus temps to clear the backlog"),
}
ACTIONS = {action: dim for action, dim, _ in FIXES.values()}

SETTLE_DAYS = 5           # time for queues to clear and deliveries to land after a fix
CHECK_DAYS = 10           # then compare this many days with the days before the incident
RECOVERED_SHARE = 0.6     # share of the lost profit that must come back


@dataclass
class AppliedFix:
    action: str
    target: Optional[str]           # e.g. "North"; None means everywhere it applies
    day: int
    rolled_back: bool = False


class World:
    def __init__(self, seed: int, fault: Optional[Fault] = None, side_events: Optional[List[Fault]] = None):
        self.seed = seed
        self.company = Company(seed, fault, side_events)
        self.fixes: List[AppliedFix] = []

    @property
    def day(self) -> int:
        return self.company.day

    @property
    def kpis(self) -> List[dict]:
        return self.company.kpis

    @property
    def fault(self) -> Fault:
        return self.company.fault

    def advance(self, days: int = 1) -> List[dict]:
        return [self.company.step() for _ in range(days)]

    # ------------------------------------------------------------------ chaos
    def inject(self, fault_type: str, params: dict) -> None:
        if fault_type not in FAULTS:
            raise ValueError(f"unknown fault {fault_type!r}")
        if self.fault.type != "none" and self.fault.fix_day is None:
            raise ValueError("something is already broken: fix it first")
        self.company.fault = FAULTS[fault_type](start_day=self.day, **params)

    # ------------------------------------------------------------------ fixes
    def apply_fix(self, action: str, target: Optional[str]) -> AppliedFix:
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        fix = AppliedFix(action, target, self.day)
        self.fixes.append(fix)
        f, dim = self.fault, ACTIONS[action]
        if f.type != "none" and f.fix_action == action and f.fix_day is None \
                and (dim is None or target is None or f.params().get(dim) == target):
            f.fix_day = self.day
        return fix

    def rollback(self, fix: AppliedFix) -> None:
        """Undo a fix. If it happened to be the right one, the problem comes back."""
        if not fix.rolled_back and self.fault.fix_day == fix.day:
            self.fault.fix_day = None
        fix.rolled_back = True

    # ------------------------------------------------------------------ output
    def result(self) -> SimResult:
        self.company.finalize()
        return SimResult(self.seed, self.day, self.fault, self.company.tables, self.kpis,
                         self.fault.answer(self.seed, self.day), self.company.canaries)

    def sync(self) -> dict:
        """Write today's state to every department's tables. Returns the answer-key row."""
        result = self.result()
        with connect_sim_writer() as conn:
            write_result(conn, result)
        return result.answer


def mean_profit(kpis: List[dict], first: int, last: int) -> float:
    rows = [k["profit"] for k in kpis[first:last + 1]]
    return sum(rows) / len(rows)


def check_recovery(kpis: List[dict], baseline: tuple, current: tuple, fix_day: int) -> dict:
    """Did profit come back after the fix? Uses only numbers a real company would have."""
    start, end = fix_day + SETTLE_DAYS, fix_day + SETTLE_DAYS + CHECK_DAYS - 1
    if len(kpis) <= end:
        raise ValueError("not enough days since the fix to judge it")
    before = mean_profit(kpis, *baseline)
    during = mean_profit(kpis, current[0], fix_day - 1)
    after = mean_profit(kpis, start, end)
    expected = during + RECOVERED_SHARE * (before - during)
    return {"before": round(before), "during": round(during), "after": round(after),
            "expected_at_least": round(expected), "recovered": after >= expected, "days": [start, end]}
