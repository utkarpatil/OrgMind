"""Sales department MCP server.

Five aggregate-only tools over the sales schema (orders and the price list). No tool can
return a customer: queries never select customer fields, and Department.minimize refuses
them anyway. Run over HTTP with `python -m mcp_servers.sales`, or connect in-process in tests.
"""
from __future__ import annotations

from typing import Dict, List, Literal, Optional

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.base import (CLEAR_CHANGE_Z, MIN_SPIKE_DAYS, Department, mean_per_day, noise_z,
                               pct_change, spike_days)

SALES = Department("sales", "sales_mcp", "SALES_DB_PASSWORD")

Metric = Literal["orders", "units", "gross_sales", "avg_unit_price", "cancel_rate", "refund_rate"]
METRICS = ("orders", "units", "gross_sales", "avg_unit_price", "cancel_rate", "refund_rate")
RATE_METRICS = {"cancel_rate", "refund_rate"}   # shares of orders; changes also given in points
METRIC_HELP = {
    "orders": "orders placed per day",
    "units": "units ordered per day",
    "gross_sales": "value of orders not cancelled at checkout, per day",
    "avg_unit_price": "average price paid per unit",
    "cancel_rate": "share of orders cancelled at checkout (any reason)",
    "refund_rate": "share of orders refunded after waiting too long to ship",
}

mcp = MCPServer(
    name="orgmind-sales",
    instructions="Sales department data: orders by day, region and product, and the price list. "
                 "Every tool returns aggregates only, plus an evidence_id to cite in claims.",
)


# ---------------------------------------------------------------------- data access
def _check_window(start: int, end: int) -> None:
    if start > end:
        raise ToolError(f"start day {start} is after end day {end}")


def _cells(start: int, end: int) -> List[dict]:
    """Totals per (day, region, product): the finest grain any tool works from."""
    _check_window(start, end)
    return SALES.query(
        """SELECT day, region, product,
                  count(*)                                                   AS orders,
                  sum(qty)                                                   AS units,
                  count(*) FILTER (WHERE status = 'cancelled')               AS cancelled,
                  count(*) FILTER (WHERE status = 'refunded')                AS refunded,
                  coalesce(sum(qty * unit_price) FILTER (WHERE status <> 'cancelled'), 0)::float
                                                                             AS gross_sales,
                  sum(qty * unit_price)::float                               AS price_x_units
           FROM sales.orders WHERE day BETWEEN %s AND %s
           GROUP BY day, region, product""", (start, end))


def _metrics(cells: List[dict], start: int, end: int) -> Dict[str, float]:
    orders = sum(c["orders"] for c in cells)
    units = sum(c["units"] for c in cells)
    return {
        "n_records": orders,
        "orders": mean_per_day(orders, start, end),
        "units": mean_per_day(units, start, end),
        "gross_sales": mean_per_day(sum(c["gross_sales"] for c in cells), start, end),
        "avg_unit_price": (sum(c["price_x_units"] for c in cells) / units) if units else None,
        "cancel_rate": (sum(c["cancelled"] for c in cells) / orders) if orders else None,
        "refund_rate": (sum(c["refunded"] for c in cells) / orders) if orders else None,
    }


def _segments(cells: List[dict], group_by: str) -> Dict[str, List[dict]]:
    if group_by == "none":
        return {"all": cells}
    out: Dict[str, List[dict]] = {}
    for c in cells:
        out.setdefault(f"{group_by}={c[group_by]}", []).append(c)
    return out


def _daily(cells: List[dict], metric: str, start: int, end: int) -> List[Optional[float]]:
    by_day: Dict[int, List[dict]] = {}
    for c in cells:
        by_day.setdefault(c["day"], []).append(c)
    return [_metrics(by_day.get(d, []), d, d)[metric] for d in range(start, end + 1)]


def _compare(metric: str, group_by: str, b0: int, b1: int, c0: int, c1: int) -> List[dict]:
    base, cur = _segments(_cells(b0, b1), group_by), _segments(_cells(c0, c1), group_by)
    rows = []
    for seg in sorted(set(base) | set(cur)):
        mb, mc = _metrics(base.get(seg, []), b0, b1), _metrics(cur.get(seg, []), c0, c1)
        daily_b = _daily(base.get(seg, []), metric, b0, b1)
        daily_c = _daily(cur.get(seg, []), metric, c0, c1)
        z, spikes = noise_z(daily_b, daily_c), spike_days(daily_b, daily_c)
        row = {"segment": seg, "metric": metric, "baseline": mb[metric], "current": mc[metric],
               "change_pct": pct_change(mb[metric], mc[metric]),
               "noise_z": z, "spike_days": spikes,
               "clear_change": (z is not None and abs(z) >= CLEAR_CHANGE_Z) or spikes >= MIN_SPIKE_DAYS,
               "n_records": min(mb["n_records"], mc["n_records"])}
        if metric in RATE_METRICS and mb[metric] is not None and mc[metric] is not None:
            row["change_points"] = round((mc[metric] - mb[metric]) * 100, 1)   # e.g. 2% -> 9% is +7 points
        rows.append(row)
    return rows


def _material(row: dict) -> bool:
    """Real and big enough to matter: clearly outside day-to-day noise, and rates must move
    2+ percentage points, other metrics 5%+."""
    if row["change_pct"] is None or row["n_records"] < 30 or not row["clear_change"]:
        return False
    if row["metric"] in RATE_METRICS:
        return abs(row.get("change_points", 0)) >= 2
    return abs(row["change_pct"]) >= 5


def _impact(row: dict) -> float:
    """Ranking score. A rate moving from 1% to 3% is +200% but small in practice, so rates are
    scored by percentage points (x3: a 10-point jump ranks like a 30% change)."""
    if row["metric"] in RATE_METRICS:
        return abs(row.get("change_points", 0)) * 3
    return abs(row["change_pct"])


# ---------------------------------------------------------------------- tools
@mcp.tool()
def overview(ctx: Context) -> dict:
    """What sales data exists: the day range, regions, products and the metrics other tools accept.
    Call this first if you are unsure which days or segments to use."""
    row = SALES.query("SELECT min(day) AS first_day, max(day) AS last_day, count(*) AS n_records, "
                      "array_agg(DISTINCT region ORDER BY region) AS regions, "
                      "array_agg(DISTINCT product ORDER BY product) AS products FROM sales.orders")[0]
    return SALES.respond(ctx, "overview", {}, {**row, "metrics": METRIC_HELP})


@mcp.tool()
def find_changes(baseline_start: int, baseline_end: int, current_start: int, current_end: int,
                 ctx: Context, top: int = 8) -> dict:
    """Scan every sales metric, overall and per region and per product, and return the largest
    changes between a baseline period and the current period (days are inclusive).
    Only clear changes are listed: ones well outside normal day-to-day variation (noise_z is
    how many standard errors the change is from zero; spike_days counts days far outside the
    baseline range, for problems that come in bursts). An empty list means sales data shows
    no real change. The best first tool for finding where sales changed."""
    changes = []
    for group_by in ("none", "region", "product"):
        for metric in METRICS:
            for row in _compare(metric, group_by, baseline_start, baseline_end, current_start, current_end):
                if _material(row):
                    changes.append(row)
    changes.sort(key=_impact, reverse=True)
    args = {"baseline": [baseline_start, baseline_end], "current": [current_start, current_end], "top": top}
    note = "" if changes else "No sales metric changed by more than normal day-to-day variation."
    return SALES.respond(ctx, "find_changes", args, {"changes": changes[:max(1, min(top, 20))], "note": note})


@mcp.tool()
def compare_periods(metric: Metric, group_by: Literal["none", "region", "product"],
                    baseline_start: int, baseline_end: int, current_start: int, current_end: int,
                    ctx: Context) -> dict:
    """Compare one metric between a baseline period and the current period, overall or split by
    region or by product. change_pct is the percentage change from baseline to current;
    clear_change says whether it is well outside normal day-to-day variation."""
    rows = _compare(metric, group_by, baseline_start, baseline_end, current_start, current_end)
    args = {"metric": metric, "group_by": group_by, "baseline": [baseline_start, baseline_end],
            "current": [current_start, current_end]}
    return SALES.respond(ctx, "compare_periods", args, {"rows": rows})


@mcp.tool()
def daily_series(metric: Metric, start_day: int, end_day: int, ctx: Context,
                 region: Optional[str] = None, product: Optional[str] = None) -> dict:
    """One metric day by day, optionally for one region and/or product. Use it to see on
    which day a change started."""
    cells = [c for c in _cells(start_day, end_day)
             if (region is None or c["region"] == region) and (product is None or c["product"] == product)]
    by_day: Dict[int, List[dict]] = {}
    for c in cells:
        by_day.setdefault(c["day"], []).append(c)
    series = [{"day": d, "value": _metrics(by_day.get(d, []), d, d)[metric],
               "n_records": _metrics(by_day.get(d, []), d, d)["n_records"]}
              for d in range(start_day, end_day + 1)]
    args = {"metric": metric, "days": [start_day, end_day], "region": region, "product": product}
    return SALES.respond(ctx, "daily_series", args, {"series": series})


@mcp.tool()
def price_changes(start_day: int, end_day: int, ctx: Context) -> dict:
    """Every change to the price list between two days: product, day, old and new price."""
    _check_window(start_day, end_day)
    rows = SALES.query(
        """SELECT product, day, prev_price::float AS old_price, unit_price::float AS new_price
           FROM (SELECT product, day, unit_price,
                        lag(unit_price) OVER (PARTITION BY product ORDER BY day) AS prev_price
                 FROM sales.price_list) p
           WHERE day BETWEEN %s AND %s AND prev_price IS NOT NULL AND unit_price <> prev_price
           ORDER BY day, product""", (start_day, end_day))
    for r in rows:
        r["change_pct"] = pct_change(r["old_price"], r["new_price"])
    return SALES.respond(ctx, "price_changes", {"days": [start_day, end_day]},
                         {"changes": rows, "note": "no price changes" if not rows else ""})


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Run the Sales MCP server over Streamable HTTP")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8101)
    a = ap.parse_args()
    mcp.run("streamable-http", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
