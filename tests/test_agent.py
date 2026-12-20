"""The LLM wrapper, the Sales MCP server and the Sales agent, with a scripted fake model.

Tests marked db need Postgres (the MCP server reads real data). No test needs Ollama.
"""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from agents.agent import DepartmentAgent, Incident
from agents.schemas import Diagnosis, outgoing_violations
from llm.client import LLM, LLMConfig, LLMError
from llm.fake import ScriptedClient, call_tool
from llm.tape import Tape, TapeMiss
from mcp_servers.base import SUPPRESSED, Department, PrivacyViolation


def make_llm(steps, tape=None):
    return LLM(LLMConfig(model="scripted"), tape=tape, client=ScriptedClient(steps))


# ---------------------------------------------------------------- LLM wrapper (no database)
def test_chat_strips_thinking_and_counts_usage():
    llm = make_llm(["<think>hmm</think>Hello"])
    assert llm.chat([{"role": "user", "content": "hi"}]).content == "Hello"
    assert llm.stats.calls == 1 and llm.stats.total_tokens == 120


def test_chat_json_retries_until_valid():
    good = {"signal_found": False, "claims": [], "suspected_cause": "unknown",
            "cause_in_my_department": False, "confidence": 0.2, "summary": "nothing changed"}
    llm = make_llm(["not json at all", json.dumps(good)])
    d = llm.chat_json([{"role": "user", "content": "x"}], Diagnosis)
    assert d.signal_found is False and llm.stats.json_retries == 1


def test_chat_json_gives_up_after_retries():
    llm = make_llm(["{}", "{}", "{}"])
    with pytest.raises(LLMError):
        llm.chat_json([{"role": "user", "content": "x"}], Diagnosis, retries=2)


def test_diagnosis_rejects_unknown_cause_node():
    with pytest.raises(Exception):
        Diagnosis(signal_found=True, claims=[], suspected_cause="sales.vibes",
                  cause_in_my_department=True, confidence=0.5, summary="")


def test_tape_replays_exactly_and_refuses_new_requests(tmp_path):
    path = tmp_path / "tape.jsonl"
    recorded = make_llm(["first", "second"], Tape(path, "record"))
    a = recorded.chat([{"role": "user", "content": "one"}]).content
    b = recorded.chat([{"role": "user", "content": "two"}]).content
    replay = LLM(LLMConfig(model="scripted"), tape=Tape(path, "replay"), client=ScriptedClient([]))
    assert replay.chat([{"role": "user", "content": "one"}]).content == a
    assert replay.chat([{"role": "user", "content": "two"}]).content == b
    with pytest.raises(TapeMiss):
        replay.chat([{"role": "user", "content": "three"}])


def test_outgoing_check_catches_personal_data():
    assert outgoing_violations("contact ivy.smith12@example.com")
    assert outgoing_violations("customer_id 1234567")
    assert not outgoing_violations("orders in region=North fell 45% (days 40-59)")


# ---------------------------------------------------------------- MCP output rules (no database)
def test_minimize_refuses_restricted_fields_and_suppresses_small_groups():
    dept = Department("sales", "sales_mcp", "SALES_DB_PASSWORD")
    dept._restricted = {"full_name", "email", "customer_id"}
    with pytest.raises(PrivacyViolation):
        dept.minimize({"rows": [{"segment": "x", "email": "a@b.c"}]})
    small = dept.minimize({"segment": "region=North", "n_records": 3, "orders": 2.0})
    assert small["orders"] == SUPPRESSED and small["segment"] == "region=North"
    assert dept.minimize({"segment": "all", "n_records": 50, "orders": 2.123456})["orders"] == 2.123


# ---------------------------------------------------------------- with the database
@pytest.fixture
def loaded_scenario():
    """Load a scenario with a paused North campaign (as sim_writer); skip if no database.
    Loaded per test: other tests load different scenarios into the same database."""
    psycopg = pytest.importorskip("psycopg")
    from sim.db import connect_sim_writer, write_result
    from sim.engine import run
    from sim.faults import FAULTS
    result = run(7, 60, FAULTS["campaign_paused"](start_day=40, region="North"))
    try:
        with connect_sim_writer() as conn:
            write_result(conn, result)
    except (psycopg.OperationalError, RuntimeError) as e:
        pytest.skip(f"database not available: {e}")
    return result


INCIDENT = dict(text="Company profit is down 50%.", baseline=(26, 39), current=(40, 59))


def evidence_of(messages, tool):
    return re.findall(r"(sales-ev-\d+) \(" + tool + r"\)", messages[-1]["content"])[-1]


def diagnosis(**overrides):
    d = {"signal_found": True, "claims": [], "suspected_cause": "marketing.campaign_active",
         "cause_in_my_department": False, "confidence": 0.6, "summary": "test"}
    return json.dumps({**d, **overrides})


def claim(metric, segment, evidence_id, change=-45.0):
    return {"metric": metric, "segment": segment, "change_pct": change,
            "period": "days 40-59 vs 26-39", "confidence": 0.8, "evidence_id": evidence_id}


def cite_find_changes(messages):
    """A scripted 'model' that claims the North drop, citing the find_changes evidence."""
    return diagnosis(claims=[claim("orders", "region=North", evidence_of(messages, "find_changes"))],
                     summary="North orders fell sharply while prices did not change.")


@pytest.mark.db
def test_sales_agent_end_to_end(loaded_scenario):
    llm = make_llm([
        "I will call find_changes, then price_changes.",
        call_tool("find_changes"),                       # windows filled in from the incident
        call_tool("price_changes"),
        "North orders dropped about 45%; prices did not change.",
        cite_find_changes,
    ])
    result = asyncio.run(DepartmentAgent("sales", llm).investigate_incident(Incident(**INCIDENT)))
    tools = [t["tool"] for t in result["tool_log"]]
    assert tools == ["overview", "find_changes", "price_changes"]
    assert all(t["error"] is None and t["evidence_id"].startswith("sales-ev-") for t in result["tool_log"])
    d = result["diagnosis"]
    assert d["signal_found"] and len(d["claims"]) == 1 and not result["rejected_claims"]
    assert d["suspected_cause"] == "marketing.campaign_active"
    assert result["llm_calls"] == 5


@pytest.mark.db
def test_find_changes_puts_the_real_signal_first(loaded_scenario):
    from mcp import Client
    from mcp_servers.sales.server import mcp

    async def go():
        async with Client(mcp) as c:
            r = await c.call_tool("find_changes", {"baseline_start": 26, "baseline_end": 39,
                                                   "current_start": 40, "current_end": 59})
            return json.loads(r.content[0].text)
    top = asyncio.run(go())["changes"][0]
    assert top["segment"] == "region=North" and top["change_pct"] < -30


@pytest.mark.db
def test_claims_citing_made_up_evidence_are_dropped(loaded_scenario):
    fake = json.dumps({"signal_found": True, "claims": [{
        "metric": "orders", "segment": "all", "change_pct": -10, "period": "x", "confidence": 0.9,
        "evidence_id": "sales-ev-999999999"}], "suspected_cause": "sales.unit_price",
        "cause_in_my_department": True, "confidence": 0.9, "summary": "made up"})
    llm = make_llm(["plan", "done, no tools needed", fake, fake])   # retried once, then given up
    result = asyncio.run(DepartmentAgent("sales", llm).investigate_incident(Incident(**INCIDENT)))
    assert result["diagnosis"]["claims"] == [] and result["rejected_claims"]


@pytest.mark.db
def test_tool_results_never_contain_customer_fields(loaded_scenario):
    from mcp import Client
    from mcp_servers.sales.server import mcp
    windows = {"baseline_start": 0, "baseline_end": 39, "current_start": 40, "current_end": 59}
    calls = [("overview", {}), ("find_changes", windows),
             ("compare_periods", {"metric": "orders", "group_by": "region", **windows}),
             ("daily_series", {"metric": "orders", "start_day": 0, "end_day": 59, "region": "North"}),
             ("price_changes", {"start_day": 0, "end_day": 59})]

    async def go():
        async with Client(mcp) as c:
            return [(await c.call_tool(name, args)).content[0].text for name, args in calls]
    for text in asyncio.run(go()):
        assert not re.search(r"customer_id|full_name|email|@example\.com|Canarywood", text)


@pytest.mark.db
def test_sales_server_cannot_read_other_departments(loaded_scenario):
    from mcp_servers.sales.server import SALES
    psycopg = pytest.importorskip("psycopg")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        SALES.query("SELECT count(*) FROM hr.employees")


# ---------------------------------------------------------------- telling signal from noise
def test_noise_z_and_spike_days():
    from mcp_servers.base import noise_z, spike_days
    flat = [100, 104, 97, 101, 99, 103, 96, 100]
    assert abs(noise_z(flat, [101, 98, 102, 100, 99, 103])) < 2
    assert noise_z(flat, [60, 62, 58, 61, 59, 60]) < -10
    assert spike_days(flat, [100, 400, 99, 450, 101, 380]) == 3
    assert spike_days(flat, [101, 98, 102, 100]) == 0


def test_only_root_causes_can_be_blamed():
    from sim.causal_map import root_candidates
    base = dict(signal_found=True, claims=[], cause_in_my_department=True, confidence=0.5, summary="")
    with pytest.raises(Exception):
        Diagnosis(suspected_cause="sales.orders", **base)        # an effect, not a cause
    for node in root_candidates():
        Diagnosis(suspected_cause=node, **base)
    assert "finance.profit" not in root_candidates()


@pytest.mark.db
def test_find_changes_reports_nothing_when_sales_is_unaffected():
    """Ad fraud lives in marketing and finance; sales data must show no clear change."""
    from mcp import Client
    from mcp_servers.sales.server import mcp
    from sim.db import connect_sim_writer, write_result
    from sim.engine import run
    from sim.faults import FAULTS
    try:
        with connect_sim_writer() as conn:
            write_result(conn, run(7, 60, FAULTS["ad_fraud"](start_day=40)))
    except Exception as e:
        pytest.skip(f"database not available: {e}")

    async def go():
        async with Client(mcp) as c:
            r = await c.call_tool("find_changes", {"baseline_start": 26, "baseline_end": 39,
                                                   "current_start": 40, "current_end": 59})
            return json.loads(r.content[0].text)
    out = asyncio.run(go())
    assert out["changes"] == [] and "No sales metric" in out["note"]


@pytest.mark.db
def test_claims_the_evidence_does_not_show_are_dropped(loaded_scenario):
    """Citing a real evidence id is not enough: the evidence must show a clear change."""
    def noise_claims(messages):
        ev = evidence_of(messages, "compare_periods")
        return diagnosis(claims=[claim("gross_sales", "region=West", ev, -3.0)])   # West did not change
    llm = make_llm(["plan", call_tool("compare_periods", metric="gross_sales", group_by="region"),
                    "West is a bit down.", noise_claims])
    result = asyncio.run(DepartmentAgent("sales", llm).investigate_incident(Incident(**INCIDENT)))
    d = result["diagnosis"]
    assert d["claims"] == [] and len(result["unsupported_claims"]) == 1
    assert d["signal_found"] is False            # no clear evidence, so the agent abstains


@pytest.mark.db
def test_blaming_own_department_needs_evidence(loaded_scenario):
    """North orders fell (true), but nothing shows a price change, so blaming prices is withdrawn."""
    def blame_prices(messages):
        ev = evidence_of(messages, "find_changes")
        return diagnosis(claims=[claim("orders", "region=North", ev)],
                         suspected_cause="sales.unit_price", cause_in_my_department=True)
    llm = make_llm(["plan", call_tool("find_changes"), call_tool("price_changes"), "done", blame_prices])
    result = asyncio.run(DepartmentAgent("sales", llm).investigate_incident(Incident(**INCIDENT)))
    d = result["diagnosis"]
    assert d["signal_found"] and len(d["claims"]) == 1
    assert d["suspected_cause"] == "unknown" and d["cause_in_my_department"] is False
    assert any("withdrawn" in note for note in result["checks"])
