"""Privacy walls and the tamper-evident log, checked against the real database.

Run with:  docker compose run --rm tools pytest
Every change these tests make is rolled back, so they leave the data as they found it.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.db
psycopg = pytest.importorskip("psycopg")
from psycopg import errors  # noqa: E402

DEPARTMENTS = {"sales": "sales_mcp", "finance": "finance_mcp", "ops": "ops_mcp",
               "marketing": "marketing_mcp", "hr": "hr_mcp"}
PROTECTED_SCHEMAS = ("meta", "answer_key", "sales", "finance", "ops", "marketing", "hr",
                     "eventlog", "evidence", "board", "learning")


def tables_in(conn, schema):
    # pg_class, not information_schema: the latter hides tables the caller cannot access
    return [r[0] for r in conn.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind = 'r' ORDER BY 1", (schema,))]


def can_select(conn, qualified_table) -> bool:
    try:
        conn.execute(f"SELECT 1 FROM {qualified_table} LIMIT 1")
        return True
    except errors.InsufficientPrivilege:
        return False
    finally:
        conn.rollback()


# ---------------------------------------------------------------- department walls
@pytest.mark.parametrize("dept,role", DEPARTMENTS.items())
def test_department_reads_only_its_own_schema(connect, dept, role):
    conn = connect(role)
    for other in DEPARTMENTS:
        for table in tables_in(conn, other):
            assert can_select(conn, f"{other}.{table}") == (other == dept), f"{role} on {other}.{table}"


@pytest.mark.parametrize("role", [*DEPARTMENTS.values(), "dashboard"])
def test_answer_key_is_unreadable(connect, role):
    conn = connect(role)
    for table in tables_in(conn, "answer_key"):
        assert not can_select(conn, f"answer_key.{table}")


def test_evaluator_can_read_answer_key(connect):
    assert can_select(connect("evaluator"), "answer_key.scenarios")


@pytest.mark.parametrize("role", DEPARTMENTS.values())
def test_meta_is_shared(connect, role):
    conn = connect(role)
    for table in tables_in(conn, "meta"):
        assert can_select(conn, f"meta.{table}")


def test_every_table_has_forced_row_level_security(connect):
    conn = connect("postgres")
    rows = conn.execute(
        "SELECT n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind = 'r' AND n.nspname = ANY(%s)", (list(PROTECTED_SCHEMAS),)).fetchall()
    assert len(rows) >= 20
    unprotected = [f"{s}.{t}" for s, t, enabled, forced in rows if not (enabled and forced)]
    assert not unprotected


def test_no_login_role_is_privileged_or_owns_tables(connect):
    conn = connect("postgres")
    logins = [r for r in DEPARTMENTS.values()] + ["sim_writer", "evaluator", "dashboard"]
    bad = conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) "
        "AND (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb)", (logins,)).fetchall()
    assert not bad
    owned = conn.execute(
        "SELECT c.relname, pg_get_userbyid(c.relowner) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = ANY(%s) AND pg_get_userbyid(c.relowner) <> 'orgmind_owner'",
        (list(PROTECTED_SCHEMAS),)).fetchall()
    assert not owned


def test_rls_still_blocks_a_mistaken_grant(connect):
    """Layer 2: even if someone grants finance access to sales data, RLS shows it nothing."""
    conn = connect("postgres")
    with conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE sim_writer")
        conn.execute("INSERT INTO sales.customers VALUES (-1, 'Test Person', 't@example.com', 'North')")
        conn.execute("RESET ROLE")
        conn.execute("GRANT USAGE ON SCHEMA sales TO finance_mcp")
        conn.execute("GRANT SELECT ON sales.customers TO finance_mcp")
        conn.execute("SET LOCAL ROLE finance_mcp")
        assert conn.execute("SELECT count(*) FROM sales.customers").fetchone()[0] == 0


# ---------------------------------------------------------------- loading simulator data
def test_simulator_can_load_a_scenario(connect):
    from sim.db import write_result
    from sim.engine import TABLE_COLUMNS, run
    from sim.faults import FAULTS

    result = run(1, 12, FAULTS["staff_quit"](start_day=5))
    conn = connect("sim_writer")
    with conn.transaction(force_rollback=True):
        write_result(conn, result)
        for table in TABLE_COLUMNS:
            count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            assert count == len(result.tables[table]), table
        stored = conn.execute("SELECT fault_type, root_dept FROM answer_key.scenarios "
                              "WHERE scenario_id = %s", (result.answer["scenario_id"],)).fetchone()
        assert stored == ("staff_quit", "hr")


# ---------------------------------------------------------------- operational event log
def insert_event(conn, **fields):
    cols = ", ".join(fields)
    marks = ", ".join(["%s"] * len(fields))
    conn.execute(f"INSERT INTO eventlog.events ({cols}) VALUES ({marks})", list(fields.values()))


def test_database_sets_actor_seq_and_hash(connect):
    """An agent cannot choose who it claims to be or where its event sits in the chain."""
    conn = connect("postgres")
    with conn.transaction(force_rollback=True):
        # become the sales agent's login (changes session_user), then try to spoof
        conn.execute("SET SESSION AUTHORIZATION sales_mcp")
        insert_event(conn, investigation_id="test-inv", kind="tool_call",
                     tool_name="orders_by_region", actor="hr_mcp", seq=999999)
        conn.execute("RESET SESSION AUTHORIZATION")
        actor, seq, max_seq = conn.execute(
            "SELECT actor, seq, (SELECT count(*) FROM eventlog.events) "
            "FROM eventlog.events ORDER BY seq DESC LIMIT 1").fetchone()
        assert actor == "sales_mcp"
        assert seq == max_seq != 999999
        assert conn.execute("SELECT eventlog.verify_chain()").fetchone()[0] is None


def test_readers_can_verify_the_chain(connect):
    assert connect("dashboard").execute("SELECT eventlog.verify_chain()").fetchone()[0] is None


@pytest.mark.parametrize("statement", [
    "UPDATE eventlog.events SET status = 'edited'",
    "DELETE FROM eventlog.events",
    "TRUNCATE eventlog.events",
])
def test_agents_cannot_change_the_event_log(connect, statement):
    conn = connect("ops_mcp")
    with pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement)
    conn.rollback()


@pytest.mark.parametrize("statement", [
    "UPDATE eventlog.events SET status = 'edited'",
    "DELETE FROM eventlog.events",
])
def test_even_the_superuser_cannot_edit_events(connect, statement):
    conn = connect("postgres")
    with conn.transaction(force_rollback=True):
        insert_event(conn, kind="status", status="ok")
        with pytest.raises(errors.RaiseException):
            with conn.transaction():
                conn.execute(statement)


def test_tampering_is_detected(connect):
    conn = connect("postgres")
    with conn.transaction(force_rollback=True):
        for i in range(3):
            insert_event(conn, investigation_id="test-inv", kind="decision", decision=f"step {i}")
        target = conn.execute("SELECT max(seq) - 1 FROM eventlog.events").fetchone()[0]
        conn.execute("ALTER TABLE eventlog.events DISABLE TRIGGER no_update_delete")
        conn.execute("UPDATE eventlog.events SET decision = 'rewritten' WHERE seq = %s", (target,))
        assert conn.execute("SELECT eventlog.verify_chain()").fetchone()[0] == target


# ---------------------------------------------------------------- restricted evidence store
def test_evidence_is_private_to_each_department(connect):
    conn = connect("postgres")
    with conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE sales_mcp")
        conn.execute("INSERT INTO evidence.items (dept, investigation_id, content) "
                     "VALUES ('sales', 'test-inv', '{\"x\": 1}')")
        with pytest.raises(errors.InsufficientPrivilege):            # cannot file as another dept
            with conn.transaction():
                conn.execute("INSERT INTO evidence.items (dept, investigation_id, content) "
                             "VALUES ('hr', 'test-inv', '{}')")
        assert conn.execute("SELECT count(*) FROM evidence.items WHERE investigation_id = 'test-inv'"
                            ).fetchone()[0] == 1
        conn.execute("RESET ROLE")
        conn.execute("SET LOCAL ROLE finance_mcp")
        assert conn.execute("SELECT count(*) FROM evidence.items WHERE investigation_id = 'test-inv'"
                            ).fetchone()[0] == 0


@pytest.mark.parametrize("role", ["dashboard", "evaluator", "sim_writer"])
def test_evidence_is_closed_to_non_departments(connect, role):
    assert not can_select(connect(role), "evidence.items")
