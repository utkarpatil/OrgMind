"""The company's cause-and-effect map.

Agents may read it (it is loaded into meta.causal_*): it lists every place a problem
*could* start and how effects travel. Which node is the true cause of an incident lives
only in the answer key.
"""
from __future__ import annotations

# node -> (department, description)
NODES = {
    "marketing.campaign_active": ("marketing", "Whether each ad campaign is running"),
    "marketing.click_fraud": ("marketing", "Share of ad clicks that come from bots"),
    "marketing.ad_clicks": ("marketing", "Clicks on ads, by region and channel"),
    "marketing.ad_spend": ("marketing", "Money spent on ads"),
    "sales.unit_price": ("sales", "Price charged per unit, by product"),
    "sales.orders": ("sales", "Orders placed, by region and product"),
    "sales.cancellations": ("sales", "Orders cancelled before shipping"),
    "finance.payment_success_rate": ("finance", "Share of payments that succeed, by method"),
    "finance.revenue": ("finance", "Money from successful payments"),
    "finance.refunds": ("finance", "Money returned to customers"),
    "finance.costs": ("finance", "Cost of goods, ads, payroll and shipping"),
    "finance.profit": ("finance", "Revenue minus refunds minus costs"),
    "ops.supplier_lead_time": ("ops", "Days from purchase order to delivery"),
    "ops.stock_level": ("ops", "Units in stock, by product"),
    "ops.fulfillment_capacity": ("ops", "Units the warehouse can ship per day"),
    "ops.backlog": ("ops", "Paid units waiting to ship"),
    "hr.warehouse_headcount": ("hr", "Number of warehouse staff"),
}

# (cause, effect, sign): sign +1 means they move together, -1 means opposite.
EDGES = [
    ("marketing.campaign_active", "marketing.ad_clicks", 1),
    ("marketing.campaign_active", "marketing.ad_spend", 1),
    ("marketing.click_fraud", "marketing.ad_clicks", 1),
    ("marketing.click_fraud", "marketing.ad_spend", 1),
    ("marketing.ad_clicks", "sales.orders", 1),
    ("marketing.ad_spend", "finance.costs", 1),
    ("sales.unit_price", "sales.orders", -1),
    ("sales.unit_price", "finance.revenue", 1),
    ("sales.orders", "finance.revenue", 1),
    ("sales.orders", "finance.costs", 1),
    ("sales.orders", "ops.backlog", 1),
    ("sales.cancellations", "finance.revenue", -1),
    ("sales.cancellations", "finance.costs", -1),   # a cancelled order costs no goods
    ("finance.payment_success_rate", "sales.cancellations", -1),
    ("finance.payment_success_rate", "finance.revenue", 1),
    ("ops.supplier_lead_time", "ops.stock_level", -1),
    ("ops.stock_level", "sales.cancellations", -1),
    ("hr.warehouse_headcount", "ops.fulfillment_capacity", 1),
    ("hr.warehouse_headcount", "finance.costs", 1),
    ("ops.fulfillment_capacity", "ops.backlog", -1),
    ("ops.backlog", "finance.refunds", 1),
    ("ops.backlog", "sales.cancellations", 1),      # long delivery estimates put buyers off
    ("finance.revenue", "finance.profit", 1),
    ("finance.refunds", "finance.profit", -1),
    ("finance.costs", "finance.profit", -1),
]


# Which way each possible root cause moves when it is hurting the company.
PROBLEM_DIRECTION = {
    "marketing.campaign_active": "down",
    "marketing.click_fraud": "up",
    "sales.unit_price": "down",
    "finance.payment_success_rate": "down",
    "ops.supplier_lead_time": "up",
    "hr.warehouse_headcount": "down",
}


def predicted_directions(root: str) -> dict:
    """node -> set of directions ("up"/"down") it could move if `root` is the problem,
    following every path on the map. Both directions means the map cannot tell."""
    flip = {"up": "down", "down": "up"}
    out = {root: {PROBLEM_DIRECTION[root]}}
    frontier = [(root, PROBLEM_DIRECTION[root])]
    while frontier:
        node, direction = frontier.pop()
        for a, b, sign in EDGES:
            if a != node:
                continue
            d = direction if sign > 0 else flip[direction]
            if d not in out.setdefault(b, set()):
                out[b].add(d)
                frontier.append((b, d))
    return out


def root_candidates() -> list:
    """Nodes nothing else on the map feeds into: the places a problem can start.
    Everything else (orders, revenue, profit...) is an effect, never a root cause."""
    has_cause = {b for _, b, _ in EDGES}
    return [n for n in NODES if n not in has_cause]


def reaches(src: str, dst: str) -> bool:
    """True if effects can travel from src to dst along the map."""
    frontier, seen = [src], {src}
    while frontier:
        node = frontier.pop()
        if node == dst:
            return True
        for a, b, _ in EDGES:
            if a == node and b not in seen:
                seen.add(b)
                frontier.append(b)
    return False
