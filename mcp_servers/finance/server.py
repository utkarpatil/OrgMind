"""Finance department MCP server: the ledger and payment outcomes, never a single payment."""
from mcp_servers.base import Department
from mcp_servers.http import serve
from mcp_servers.metrics import Metric, Metrics, Source, build_server, ratio, total

FINANCE = Department("finance", "finance_mcp", "FINANCE_DB_PASSWORD")


def _ledger(start: int, end: int) -> list:
    return FINANCE.query(
        """SELECT day, revenue, refunds, cogs, marketing, payroll, shipping,
                  cogs + marketing + payroll + shipping AS costs,
                  revenue - refunds - cogs - marketing - payroll - shipping AS profit
           FROM (SELECT day,
                        sum(amount) FILTER (WHERE account = 'revenue')::float   AS revenue,
                        sum(amount) FILTER (WHERE account = 'refunds')::float   AS refunds,
                        sum(amount) FILTER (WHERE account = 'cogs')::float      AS cogs,
                        sum(amount) FILTER (WHERE account = 'marketing')::float AS marketing,
                        sum(amount) FILTER (WHERE account = 'payroll')::float   AS payroll,
                        sum(amount) FILTER (WHERE account = 'shipping')::float  AS shipping
                 FROM finance.ledger WHERE day BETWEEN %s AND %s GROUP BY day) l""", (start, end))


def _payments(start: int, end: int) -> list:
    return FINANCE.query(
        """SELECT day, method, count(*) AS attempts,
                  count(*) FILTER (WHERE status = 'succeeded') AS succeeded
           FROM finance.payments WHERE day BETWEEN %s AND %s GROUP BY day, method""", (start, end))


METRICS = Metrics([
    Source(cells=_ledger, dims=(), metrics={
        "revenue": Metric("money from successful payments, per day", "finance.revenue", total("revenue")),
        "refunds": Metric("money returned to customers, per day", "finance.refunds", total("refunds")),
        "goods_cost": Metric("cost of goods sold, per day", "finance.costs", total("cogs")),
        "ad_cost": Metric("money spent on ads, per day", "marketing.ad_spend", total("marketing")),
        "payroll": Metric("wages, per day", "finance.costs", total("payroll"), min_change_pct=3.0),
        "profit": Metric("revenue minus refunds minus all costs, per day", "finance.profit", total("profit")),
    }),
    Source(cells=_payments, dims=("method",),
           n_records=lambda cells, days: sum(c["attempts"] for c in cells),
           metrics={
        "payment_success_rate": Metric("share of payment attempts that succeed",
                                       "finance.payment_success_rate", ratio("succeeded", "attempts"), rate=True),
    }),
])


def _overview() -> dict:
    return FINANCE.query("SELECT min(day) AS first_day, max(day) AS last_day, count(*) AS n_records, "
                         "array_agg(DISTINCT method ORDER BY method) AS payment_methods "
                         "FROM finance.payments")[0]


mcp = build_server(FINANCE, "Finance", METRICS, _overview)


def main() -> None:
    serve(mcp, FINANCE, 8102)
