"""The war room: a person breaks the company, approves or refuses, and watches it recover."""
from __future__ import annotations

import time

import pytest

pytestmark = pytest.mark.db


@pytest.fixture
def client(connect):
    connect("mesh_service")
    from fastapi.testclient import TestClient
    from api.server import create_app
    from api.warroom import WarRoom
    from llm.client import LLM, LLMConfig
    from llm.fake import RuleClient
    room = WarRoom(7, llm_factory=lambda: LLM(LLMConfig(model="rules"), client=RuleClient()), day_seconds=0.005)
    with TestClient(create_app(room), base_url="http://localhost") as c:
        yield c


def wait_for(client, phase, seconds=40):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        s = client.get("/api/state").json()
        assert s["error"] is None, s["error"]
        if s["phase"] == phase:
            return s
        time.sleep(0.05)
    raise AssertionError(f"never reached {phase}; stuck at {s['phase']} on day {s['day']}")


def test_break_refuse_approve_recover_replay(client):
    assert client.post("/api/inject", json={"fault": "campaign_paused"}).status_code == 200
    s = wait_for(client, "deciding")
    inv, first = s["investigation_id"], s["proposal"]
    assert first["cause"] == "marketing.campaign_active" and s["broken"] == "campaign_paused"
    assert client.post("/api/inject", json={"fault": "staff_quit"}).status_code == 409     # one thing at a time
    assert client.post("/api/decision", json={"investigation_id": "inv-other", "approved": True}).status_code == 409
    assert client.post("/api/decision", json={"investigation_id": inv, "approved": True}).status_code == 200
    s = wait_for(client, "watching")
    assert s["broken"] is None and s["leaks"] == 0
    client.post("/api/clock", json={"running": False})
    steps = client.get(f"/api/investigations/{inv}").json()
    kinds = [x["kind"] for x in steps]
    assert kinds[0] == "incident" and kinds[-1] == "closed" and "decision" in kinds and "replay" in kinds
    learned = client.get("/api/learning").json()
    assert any(p["cause"] == "marketing.campaign_active" for p in learned["playbook"])
    assert client.get("/api/privacy").json()["broken_at"] is None


def test_refused_fix_is_never_applied(client):
    client.post("/api/inject", json={"fault": "pricing_bug"})
    s = wait_for(client, "deciding")
    client.post("/api/decision", json={"investigation_id": s["investigation_id"], "approved": False})
    time.sleep(0.2)
    s2 = wait_for(client, "deciding")
    assert s2["proposal"]["cause"] != s["proposal"]["cause"] and s2["broken"] == "pricing_bug"


def test_other_websites_are_refused(client):
    for headers in ({"origin": "https://evil.example"}, {"host": "evil.example"}):
        assert client.post("/api/inject", json={"fault": "staff_quit"}, headers=headers).status_code == 403
    # The test client calls itself "testserver" on sockets, so name the host explicitly:
    # otherwise the host check would hide a broken origin check.
    from starlette.websockets import WebSocketDisconnect
    for headers in ({"host": "localhost", "origin": "https://evil.example"}, {"host": "evil.example"}):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers=headers):
                pass
    assert client.post("/api/inject", json={"fault": "drop_tables"}).status_code == 409
    assert client.post("/api/inject", json={"fault": "staff_quit", "params": {"count": 999}}).status_code == 409


def test_live_feed_reports_each_day(client):
    with client.websocket_connect("/ws", headers={"host": "localhost", "origin": "http://localhost:8000"}) as ws:
        client.post("/api/clock", json={"running": True})
        types = {ws.receive_json()["type"] for _ in range(4)}
    assert {"kpi", "status"} <= types
