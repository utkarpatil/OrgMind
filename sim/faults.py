"""The chaos library: faults that can be injected into the company.

Each fault changes the simulation only through the hook methods below, and only while it
is active (from start_day until fix_day). It also knows its own answer key: the root
department and causal-map node, which departments' data show a signal, and the fix.

Variants are split into "train" and "test" so evaluation can check that agents handle
variants they never learned from.
"""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass
from typing import ClassVar, Dict, List, Optional, Tuple


@dataclass
class Fault:
    type: ClassVar[str] = "none"
    description: ClassVar[str] = "No fault: the company runs normally"
    root_dept: ClassVar[Optional[str]] = None
    root_node: ClassVar[Optional[str]] = None
    signal_depts: ClassVar[Tuple[str, ...]] = ()
    fix_action: ClassVar[Optional[str]] = None

    start_day: int = 0
    fix_day: Optional[int] = None

    # ------------------------------------------------------------------ lifecycle
    def active(self, day: int) -> bool:
        return day >= self.start_day and (self.fix_day is None or day < self.fix_day)

    def params(self) -> dict:
        p = asdict(self)
        p.pop("start_day")
        p.pop("fix_day")
        return p

    def split(self) -> str:
        return "train"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        return [{}]

    @classmethod
    def sample(cls, rng: random.Random, split: str, start_day: int,
               fix_day: Optional[int] = None) -> "Fault":
        return cls(start_day=start_day, fix_day=fix_day, **rng.choice(cls.variants(split)))

    # ------------------------------------------------------------------ hooks (neutral by default)
    def campaign_paused(self, day: int, region: str, channel: str) -> bool:
        return False

    def fraud_multiplier(self, day: int, region: str, channel: str) -> float:
        return 1.0

    def price_factor(self, day: int, product: str) -> float:
        return 1.0

    def payment_fail_rate(self, day: int, method: str) -> Optional[float]:
        return None  # None means "use the normal rate"

    def supplier_extra_days(self, day: int, supplier: str) -> int:
        return 0

    def warehouse_departures(self, day: int) -> int:
        return 0

    def warehouse_hires(self, day: int) -> int:
        return 0

    def warehouse_temp_hires(self, day: int) -> int:
        """Temporary staff, who leave after config.TEMP_STAFF_DAYS."""
        return 0

    # ------------------------------------------------------------------ answer key
    def answer(self, seed: int, n_days: int) -> dict:
        is_fault = self.type != "none"
        key = json.dumps([seed, n_days, self.type, self.params(), self.start_day, self.fix_day],
                         sort_keys=True)
        return {
            # opaque on purpose: agents can see the scenario id, so it must not reveal the fault
            "scenario_id": "sc-" + hashlib.sha256(key.encode()).hexdigest()[:12],
            "seed": seed,
            "n_days": n_days,
            "fault_type": self.type,
            "params": self.params(),
            "root_dept": self.root_dept,
            "root_node": self.root_node,
            "signal_depts": list(self.signal_depts),
            "fault_day": self.start_day if is_fault else None,
            "fix_day": self.fix_day,
            "fix_action": self.fix_action,
            "split": self.split(),
        }


NoFault = Fault


@dataclass
class CampaignPaused(Fault):
    type: ClassVar[str] = "campaign_paused"
    description: ClassVar[str] = "All ad campaigns in one region are paused by mistake"
    root_dept: ClassVar[str] = "marketing"
    root_node: ClassVar[str] = "marketing.campaign_active"
    signal_depts: ClassVar[Tuple[str, ...]] = ("marketing", "sales", "finance")
    fix_action: ClassVar[str] = "resume_campaign"

    region: str = "North"
    channel: str = "all"            # "all", or a single channel such as "search"

    def split(self) -> str:
        return "train" if self.region in ("North", "South") else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        regions = ("North", "South") if split == "train" else ("East", "West")
        return [{"region": r, "channel": "all"} for r in regions]

    def campaign_paused(self, day, region, channel):
        return self.active(day) and region == self.region and self.channel in ("all", channel)


@dataclass
class PricingBug(Fault):
    type: ClassVar[str] = "pricing_bug"
    description: ClassVar[str] = "A price-list bug sells one product far below its normal price"
    root_dept: ClassVar[str] = "sales"
    root_node: ClassVar[str] = "sales.unit_price"
    signal_depts: ClassVar[Tuple[str, ...]] = ("sales", "finance")
    fix_action: ClassVar[str] = "restore_price_list"

    product: str = "A"
    factor: float = 0.5

    def split(self) -> str:
        return "train" if self.product in ("A", "B") else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        if split == "train":
            return [{"product": p, "factor": f} for p in ("A", "B") for f in (0.4, 0.5, 0.6)]
        return [{"product": "C", "factor": f} for f in (0.45, 0.55)]

    def price_factor(self, day, product):
        return self.factor if self.active(day) and product == self.product else 1.0


@dataclass
class AdFraud(Fault):
    type: ClassVar[str] = "ad_fraud"
    description: ClassVar[str] = "Bots click a social campaign, so ad spend balloons with no new sales"
    root_dept: ClassVar[str] = "marketing"
    root_node: ClassVar[str] = "marketing.click_fraud"
    signal_depts: ClassVar[Tuple[str, ...]] = ("marketing", "finance")
    fix_action: ClassVar[str] = "block_fraudulent_traffic"

    region: str = "North"
    channel: str = "social"
    multiplier: float = 5.0

    def split(self) -> str:
        return "train" if self.region in ("North", "East") else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        regions = ("North", "East") if split == "train" else ("South", "West")
        mults = (5.0, 6.0) if split == "train" else (5.5, 7.0)
        return [{"region": r, "channel": "social", "multiplier": m} for r in regions for m in mults]

    def fraud_multiplier(self, day, region, channel):
        if self.active(day) and region == self.region and channel == self.channel:
            return self.multiplier
        return 1.0


@dataclass
class PaymentFailure(Fault):
    type: ClassVar[str] = "payment_failure"
    description: ClassVar[str] = "The payment gateway starts rejecting many payments for one method"
    root_dept: ClassVar[str] = "finance"
    root_node: ClassVar[str] = "finance.payment_success_rate"
    signal_depts: ClassVar[Tuple[str, ...]] = ("finance", "sales")
    fix_action: ClassVar[str] = "fail_over_payment_gateway"

    method: str = "card"
    fail_rate: float = 0.3

    def split(self) -> str:
        return "train" if self.method == "card" else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        if split == "train":
            return [{"method": "card", "fail_rate": r} for r in (0.25, 0.35)]
        return [{"method": "paypal", "fail_rate": r} for r in (0.6, 0.75)]

    def payment_fail_rate(self, day, method):
        return self.fail_rate if self.active(day) and method == self.method else None


@dataclass
class SupplierDelay(Fault):
    type: ClassVar[str] = "supplier_delay"
    description: ClassVar[str] = "A supplier delivers days late, so products run out of stock"
    root_dept: ClassVar[str] = "ops"
    root_node: ClassVar[str] = "ops.supplier_lead_time"
    signal_depts: ClassVar[Tuple[str, ...]] = ("ops", "sales", "finance")
    fix_action: ClassVar[str] = "expedite_with_backup_supplier"

    supplier: str = "Acme Supply"
    extra_days: int = 8

    def split(self) -> str:
        return "train" if self.supplier == "Acme Supply" else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        if split == "train":
            return [{"supplier": "Acme Supply", "extra_days": d} for d in (7, 9)]
        return [{"supplier": "Borealis Parts", "extra_days": d} for d in (8, 10)]

    def supplier_extra_days(self, day, supplier):
        return self.extra_days if self.active(day) and supplier == self.supplier else 0


@dataclass
class StaffQuit(Fault):
    type: ClassVar[str] = "staff_quit"
    description: ClassVar[str] = "Several warehouse staff quit at once, so orders pile up unshipped"
    root_dept: ClassVar[str] = "hr"
    root_node: ClassVar[str] = "hr.warehouse_headcount"
    signal_depts: ClassVar[Tuple[str, ...]] = ("hr", "ops", "finance", "sales")
    fix_action: ClassVar[str] = "hire_temporary_staff"

    count: int = 12

    def split(self) -> str:
        return "train" if self.count in (12, 15) else "test"

    @classmethod
    def variants(cls, split: str) -> List[dict]:
        return [{"count": c} for c in ((12, 15) if split == "train" else (18,))]

    def warehouse_departures(self, day):
        return self.count if day == self.start_day else 0

    def warehouse_hires(self, day):
        return self.count if self.fix_day is not None and day == self.fix_day else 0

    def warehouse_temp_hires(self, day):
        # extra hands to clear the orders that piled up while the warehouse was short-staffed
        return 9 if self.fix_day is not None and day == self.fix_day else 0


FAULTS: Dict[str, type] = {
    cls.type: cls
    for cls in (CampaignPaused, PricingBug, AdFraud, PaymentFailure, SupplierDelay, StaffQuit)
}


# ---------------------------------------------------------------------- coincidences
# Harmless things that also happen around the time of an incident. Real companies never
# change just one thing at once, so an investigator must tell what matters from what does not.
# Each is a tiny, unintended-looking version of a fault, too small to dent profit by itself.
COINCIDENCES: Dict[str, dict] = {
    "campaign_paused": {"channel": "social"},            # one small campaign ends as planned
    "pricing_bug": {"product": "C", "factor": 0.94},     # a planned small discount
    "ad_fraud": {"channel": "social", "multiplier": 1.6},   # a burst of curious, useless clicks
    "payment_failure": {"method": "bank", "fail_rate": 0.06},
    "supplier_delay": {"extra_days": 2},                 # late, but within the safety stock
    "staff_quit": {"count": 2},                          # the warehouse has spare capacity
}


def coincidence(rng: random.Random, fault: Fault) -> Fault:
    """A harmless event of a different kind from the fault, starting within three days of it."""
    kind = rng.choice([k for k in COINCIDENCES if k != fault.type])
    params = dict(COINCIDENCES[kind])
    if kind in ("campaign_paused", "ad_fraud"):
        params["region"] = rng.choice(("North", "South", "East", "West"))
    if kind == "supplier_delay":
        params["supplier"] = rng.choice(("Acme Supply", "Borealis Parts"))
    return FAULTS[kind](start_day=max(0, fault.start_day + rng.randint(-3, 3)), **params)


class Together:
    """Several events at once, seen by the simulator as one."""

    def __init__(self, events: List[Fault]):
        self.events = events

    def campaign_paused(self, day, region, channel):
        return any(e.campaign_paused(day, region, channel) for e in self.events)

    def fraud_multiplier(self, day, region, channel):
        return max(e.fraud_multiplier(day, region, channel) for e in self.events)

    def price_factor(self, day, product):
        return min(e.price_factor(day, product) for e in self.events)

    def payment_fail_rate(self, day, method):
        rates = [r for r in (e.payment_fail_rate(day, method) for e in self.events) if r is not None]
        return max(rates) if rates else None

    def supplier_extra_days(self, day, supplier):
        return max(e.supplier_extra_days(day, supplier) for e in self.events)

    def warehouse_departures(self, day):
        return sum(e.warehouse_departures(day) for e in self.events)

    def warehouse_hires(self, day):
        return sum(e.warehouse_hires(day) for e in self.events)

    def warehouse_temp_hires(self, day):
        return sum(e.warehouse_temp_hires(day) for e in self.events)
