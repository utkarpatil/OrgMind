"""An outside partner that joins the war room over A2A, for example a payment provider's or
supplier's own status agent.

    python -m mesh.outside_agent --name "PayFast status" --report finance.payment_success_rate
    python -m mesh.outside_agent                       # a partner with nothing to report

Then add http://127.0.0.1:8300 under "Add an outside agent" in the dashboard (with Docker: start
it with --public-host host.docker.internal and add http://host.docker.internal:8300). It is
asked only when our own departments cannot settle a case. It receives company-level profit
figures and the lead's typed claims, never department data, and its word counts for less
because its evidence cannot be checked.
"""
from __future__ import annotations

import argparse

from agents.schemas import Claim
from sim.causal_map import PROBLEM_DIRECTION

from .agent_service import a2a_app, build_card
from .messages import FeedbackReply, FeedbackRequest, HealthReply, HealthRequest, InvestigateReply

METRICS = {"marketing.campaign_active": "active_campaigns", "marketing.click_fraud": "bot_click_share",
           "sales.unit_price": "avg_unit_price", "finance.payment_success_rate": "payment_success_rate",
           "ops.supplier_lead_time": "lead_time_days", "hr.warehouse_headcount": "headcount"}


def partner(report: str | None):
    async def handle(request):
        if isinstance(request, HealthRequest):
            return HealthReply(unusual=report is not None, clear_changes=int(report is not None), strength=0.0)
        if isinstance(request, FeedbackRequest):
            return FeedbackReply(stored=False)
        if report is None:
            return InvestigateReply(signal_found=False, suspected_cause="unknown", confidence=0.0, claims=[])
        return InvestigateReply(signal_found=True, suspected_cause=report, confidence=0.8, claims=[
            Claim(metric=METRICS[report], node=report, segment="all", direction=PROBLEM_DIRECTION[report],
                  confidence=0.8, evidence_id="status-ev-1")])
    return handle


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="Partner")
    ap.add_argument("--report", choices=sorted(METRICS), help="the problem this partner knows about")
    ap.add_argument("--port", type=int, default=8300)
    ap.add_argument("--public-host", default="127.0.0.1",
                    help="how the war room reaches this Mac: host.docker.internal if it runs in Docker")
    a = ap.parse_args()
    card = build_card(a.name, "Reports problems on the partner's own side", f"http://{a.public_host}:{a.port}/",
                      {"investigate": "Say whether something is wrong on our side"}, ["partner"])
    uvicorn.run(a2a_app(card, partner(a.report)), host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
