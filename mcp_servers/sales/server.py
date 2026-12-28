"""Sales department MCP server: orders and the price list.

No tool can return a customer: queries never select customer fields, and
Department.minimize refuses them anyway.
"""
from mcp.server.mcpserver import Context

from mcp_servers.base import Department, pct_change
from mcp_servers.http import serve
from mcp_servers.metrics import Metric, Metrics, Source, build_server, check_window, ratio, total

SALES = Department("sales", "sales_mcp", "SALES_DB_PASSWORD")


def _cells(start: int, end: int) -> list:
    """Totals per (day, region, product): the finest grain any tool works from."""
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


METRICS = Metrics([Source(
    cells=_cells, dims=("region", "product"),
    n_records=lambda cells, days: sum(c["orders"] for c in cells),
    metrics={
        "orders": Metric("orders placed per day", "sales.orders", total("orders")),
        "units": Metric("units ordered per day", "sales.orders", total("units")),
        "gross_sales": Metric("value of orders not cancelled at checkout, per day", "finance.revenue",
                              total("gross_sales")),
        "avg_unit_price": Metric("average price paid per unit", "sales.unit_price",
                                 ratio("price_x_units", "units")),
        "cancel_rate": Metric("share of orders cancelled at checkout (any reason)", "sales.cancellations",
                              ratio("cancelled", "orders"), rate=True),
        "refund_rate": Metric("share of orders refunded after waiting too long to ship", "finance.refunds",
                              ratio("refunded", "orders"), rate=True),
    })])


def _overview() -> dict:
    return SALES.query("SELECT min(day) AS first_day, max(day) AS last_day, count(*) AS n_records, "
                       "array_agg(DISTINCT region ORDER BY region) AS regions, "
                       "array_agg(DISTINCT product ORDER BY product) AS products FROM sales.orders")[0]


mcp = build_server(SALES, "Sales", METRICS, _overview)


@mcp.tool()
def price_changes(start_day: int, end_day: int, ctx: Context) -> dict:
    """Every change to the price list between two days: product, day, old and new price."""
    check_window(start_day, end_day)
    rows = SALES.query(
        """SELECT product, day, prev_price::float AS old_price, unit_price::float AS new_price
           FROM (SELECT product, day, unit_price,
                        lag(unit_price) OVER (PARTITION BY product ORDER BY day) AS prev_price
                 FROM sales.price_list) p
           WHERE day BETWEEN %s AND %s AND prev_price IS NOT NULL AND unit_price <> prev_price
           ORDER BY day, product""", (start_day, end_day))
    for r in rows:
        # same shape as a find_changes row, so claims citing it are checked the same way
        r.update(metric="avg_unit_price", node="sales.unit_price", segment=f"product={r.pop('product')}",
                 change_pct=pct_change(r["old_price"], r["new_price"]), clear_change=True,
                 direction="up" if r["new_price"] > r["old_price"] else "down")
    return SALES.respond(ctx, "price_changes", {"days": [start_day, end_day]},
                         {"changes": rows, "note": "" if rows else "no price changes"})


def main() -> None:
    serve(mcp, SALES, 8101)
