"""HR department MCP server: headcount and attrition by team.

Only team totals exist here. Salaries, names and emails are never queried, and teams of
fewer than five people are suppressed by Department.minimize.
"""
from mcp_servers.base import MIN_GROUP_SIZE, Department
from mcp_servers.http import serve
from mcp_servers.metrics import Metric, Metrics, Source, build_server, ratio, total

HR = Department("hr", "hr_mcp", "HR_DB_PASSWORD")


def _cells(start: int, end: int) -> list:
    return HR.query("SELECT day, team, headcount, departures, hires FROM hr.headcount_daily "
                    "WHERE day BETWEEN %s AND %s", (start, end))


METRICS = Metrics([Source(
    cells=_cells, dims=("team",),
    n_records=lambda cells, days: round(sum(c["headcount"] for c in cells) / max(1, days)),
    min_records=MIN_GROUP_SIZE,
    metrics={
        "headcount": Metric("people employed", "hr.warehouse_headcount", total("headcount")),
        "attrition_rate": Metric("share of staff leaving per day", "hr.warehouse_headcount",
                                 ratio("departures", "headcount"), rate=True),
    })])


def _overview() -> dict:
    row = HR.query("SELECT min(day) AS first_day, max(day) AS last_day FROM hr.headcount_daily")[0]
    row["teams"] = [r["team"] for r in HR.query("SELECT DISTINCT team FROM hr.headcount_daily ORDER BY 1")]
    return row


mcp = build_server(HR, "HR", METRICS, _overview)


def main() -> None:
    serve(mcp, HR, 8105)
