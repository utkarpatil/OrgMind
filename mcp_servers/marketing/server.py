"""Marketing department MCP server: ad campaigns by region and channel."""
from mcp_servers.base import Department
from mcp_servers.http import serve
from mcp_servers.metrics import Metric, Metrics, Source, build_server, ratio, total

MARKETING = Department("marketing", "marketing_mcp", "MARKETING_DB_PASSWORD")


def _cells(start: int, end: int) -> list:
    return MARKETING.query(
        """SELECT d.day, c.region, c.channel, d.clicks, d.impressions, d.spend::float AS spend,
                  (d.status = 'active')::int AS active
           FROM marketing.campaign_daily d JOIN marketing.campaigns c USING (campaign_id)
           WHERE d.day BETWEEN %s AND %s""", (start, end))


METRICS = Metrics([Source(cells=_cells, dims=("region", "channel"), metrics={
    "active_campaigns": Metric("ad campaigns running", "marketing.campaign_active", total("active")),
    "ad_clicks": Metric("clicks on ads per day", "marketing.ad_clicks", total("clicks")),
    "ad_spend": Metric("money spent on ads per day", "marketing.ad_spend", total("spend")),
    "clicks_per_view": Metric("ad clicks per time an ad is shown; far above normal suggests bots",
                              "marketing.click_fraud", ratio("clicks", "impressions"), min_change_pct=25.0),
})])


def _overview() -> dict:
    return MARKETING.query(
        "SELECT min(d.day) AS first_day, max(d.day) AS last_day, "
        "array_agg(DISTINCT c.region ORDER BY c.region) AS regions, "
        "array_agg(DISTINCT c.channel ORDER BY c.channel) AS channels "
        "FROM marketing.campaign_daily d JOIN marketing.campaigns c USING (campaign_id)")[0]


mcp = build_server(MARKETING, "Marketing", METRICS, _overview)


def main() -> None:
    serve(mcp, MARKETING, 8104)
