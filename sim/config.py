"""Constants that define the simulated company in its healthy state.

Rough daily picture with no fault: ~175 orders, ~280 units, ~$18k revenue, ~$2k profit.
"""
from __future__ import annotations

from dataclasses import dataclass

REGIONS = ("North", "South", "East", "West")


@dataclass(frozen=True)
class Product:
    base_price: float
    unit_cost: float
    supplier: str
    mix: float  # share of demand


PRODUCTS = {
    "A": Product(base_price=40.0, unit_cost=20.0, supplier="Acme Supply", mix=0.50),
    "B": Product(base_price=75.0, unit_cost=38.0, supplier="Acme Supply", mix=0.35),
    "C": Product(base_price=120.0, unit_cost=62.0, supplier="Borealis Parts", mix=0.15),
}


@dataclass(frozen=True)
class Channel:
    daily_budget: float
    cpc: float         # cost per click
    ctr: float         # clicks per impression
    conversion: float  # orders per genuine click


CHANNELS = {
    "search": Channel(daily_budget=300.0, cpc=1.5, ctr=0.04, conversion=0.10),
    "social": Channel(daily_budget=200.0, cpc=0.8, ctr=0.012, conversion=0.015),
}

ORGANIC_ORDERS_PER_REGION = 20.0
PRICE_ELASTICITY = 0.6           # demand ~ (base_price / price) ** elasticity
QTY_WEIGHTS = ((1, 0.55), (2, 0.30), (3, 0.15))
AVG_QTY = sum(q * w for q, w in QTY_WEIGHTS)

PAYMENT_METHODS = (("card", 0.70), ("paypal", 0.20), ("bank", 0.10))
BASE_PAYMENT_FAIL = {"card": 0.015, "paypal": 0.010, "bank": 0.005}

SUPPLIER_LEAD_DAYS = {"Acme Supply": 4, "Borealis Parts": 5}
REORDER_BUFFER_DAYS = 3          # reorder when stock + on order < (lead + buffer) days of demand
TARGET_STOCK_DAYS = 14

UNITS_PER_WAREHOUSE_WORKER = 32
BACKLOG_REFUND_DAYS = 4          # customers cancel (and are refunded) after waiting this long
TEMP_STAFF_DAYS = 10             # temporary warehouse staff hired by a fix stay this long
WALKAWAY_PER_DAY = 0.15          # chance a customer gives up, per day of delivery wait beyond 1
WALKAWAY_MAX = 0.6
SHIPPING_COST_PER_UNIT = 1.2

N_CUSTOMERS = 2000
STARTING_CASH = 250_000.0

# team -> (headcount, base salary)
TEAMS = {
    "warehouse": (10, 38_000),
    "sales": (6, 60_000),
    "marketing": (4, 65_000),
    "finance": (3, 70_000),
    "operations": (3, 62_000),
    "hr": (2, 58_000),
}


def orders_per_region() -> float:
    return ORGANIC_ORDERS_PER_REGION + sum(
        ch.daily_budget / ch.cpc * ch.conversion for ch in CHANNELS.values()
    )


def expected_daily_units() -> dict:
    per_region = orders_per_region()
    return {p: len(REGIONS) * per_region * prod.mix * AVG_QTY for p, prod in PRODUCTS.items()}
