"""Operations department MCP server: suppliers, stock and the warehouse."""
from mcp_servers.base import Department
from mcp_servers.http import serve
from mcp_servers.metrics import Cells, Metric, Metrics, Source, build_server, total

OPS = Department("ops", "ops_mcp", "OPS_DB_PASSWORD")


def _fulfillment(start: int, end: int) -> list:
    return OPS.query("SELECT day, capacity_units, shipped_units, backlog_units "
                     "FROM ops.fulfillment_daily WHERE day BETWEEN %s AND %s", (start, end))


def _inventory(start: int, end: int) -> list:
    return OPS.query("SELECT day, product, closing_stock FROM ops.inventory_daily "
                     "WHERE day BETWEEN %s AND %s", (start, end))


def _lead_times(start: int, end: int) -> list:
    """Each supplier's delivery time as seen on each day: the contract time, or longer while
    any of its orders is overdue (days since that order was placed)."""
    return OPS.query(
        """SELECT d.day, s.supplier,
                  greatest(s.contract_lead_days, coalesce(max(d.day - p.ordered_day), 0))::int AS lead_days
           FROM generate_series(%s::int, %s::int) AS d(day)
           CROSS JOIN ops.suppliers s
           LEFT JOIN ops.purchase_orders p ON p.supplier = s.supplier AND d.day > p.expected_day
                AND d.day <= coalesce(p.arrived_day, d.day)
           GROUP BY d.day, s.supplier, s.contract_lead_days""", (start, end))


def _mean_lead(cells: Cells, days: int):
    return sum(c["lead_days"] for c in cells) / len(cells) if cells else None


METRICS = Metrics([
    Source(cells=_fulfillment, dims=(), metrics={
        "warehouse_capacity": Metric("units the warehouse can ship per day", "ops.fulfillment_capacity",
                                     total("capacity_units")),
        "backlog_units": Metric("paid units waiting to ship", "ops.backlog", total("backlog_units")),
    }),
    Source(cells=_inventory, dims=("product",), metrics={
        # stock normally saws up and down with each delivery, so only big moves count
        "stock_level": Metric("units in stock at day end", "ops.stock_level", total("closing_stock"),
                              min_change_pct=30.0),
    }),
    Source(cells=_lead_times, dims=("supplier",), metrics={
        "supplier_lead_time": Metric("days from purchase order to delivery", "ops.supplier_lead_time",
                                     _mean_lead),
    }),
])


def _overview() -> dict:
    row = OPS.query("SELECT min(day) AS first_day, max(day) AS last_day FROM ops.fulfillment_daily")[0]
    row["suppliers"] = [r["supplier"] for r in OPS.query("SELECT supplier FROM ops.suppliers ORDER BY 1")]
    row["products"] = [r["product"] for r in OPS.query("SELECT DISTINCT product FROM ops.inventory_daily ORDER BY 1")]
    return row


mcp = build_server(OPS, "Operations", METRICS, _overview)


def main() -> None:
    serve(mcp, OPS, 8103)
