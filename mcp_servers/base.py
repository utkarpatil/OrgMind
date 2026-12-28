"""Shared plumbing for the department MCP servers.

Every server logs into Postgres with its own department-only role, so even a buggy tool
cannot read another department's data: the database refuses. On top of that, every tool
result passes through minimize() before it leaves the server:

  * restricted fields (names, emails, salaries, personal ids; see meta.field_classes)
    are refused outright, so a tool that tried to return one fails loudly in tests;
  * aggregates built from fewer than MIN_GROUP_SIZE records are suppressed, so a
    "group" of one person cannot leak an individual's value.

Each result is also filed in the restricted evidence store (evidence.items) and returns
an evidence_id, so claims made later can point at exactly what they are based on.
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

import psycopg
from psycopg.types.json import Jsonb

from common import env

MIN_GROUP_SIZE = 5
INVESTIGATION_META_KEY = "orgmind/investigation_id"
SUPPRESSED = "suppressed (fewer than 5 records)"


class PrivacyViolation(RuntimeError):
    pass


class Department:
    """Database access and output rules for one department's MCP server."""

    def __init__(self, dept: str, db_role: str, password_env: str):
        self.dept, self.db_role, self.password_env = dept, db_role, password_env
        self._restricted: Optional[set] = None

    # ------------------------------------------------------------------ database
    def dsn(self) -> str:
        host = env.get("DB_HOST", "localhost")
        port = env.get("DB_PORT", "5432")
        name = env.get("DB_NAME", "orgmind")
        return f"host={host} port={port} dbname={name} user={self.db_role} password={env.require(self.password_env)}"

    @contextmanager
    def connect(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self.dsn(), autocommit=True) as conn:
            yield conn

    def query(self, sql: str, params: Any = None) -> List[dict]:
        with self.connect() as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def restricted_columns(self) -> set:
        if self._restricted is None:
            rows = self.query("SELECT column_name FROM meta.field_classes "
                              "WHERE schema_name = %s AND data_class = 'restricted'", (self.dept,))
            self._restricted = {r["column_name"] for r in rows}
        return self._restricted

    # ------------------------------------------------------------------ output rules
    def minimize(self, value: Any) -> Any:
        """Refuse restricted fields and suppress small groups, recursively."""
        if isinstance(value, dict):
            leaked = self.restricted_columns() & set(value)
            if leaked:
                raise PrivacyViolation(f"tool output contains restricted field(s): {sorted(leaked)}")
            n = value.get("n_records")
            if isinstance(n, int) and n < MIN_GROUP_SIZE:
                return {k: (v if k in ("segment", "n_records") else SUPPRESSED) for k, v in value.items()}
            return {k: self.minimize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.minimize(v) for v in value]
        if isinstance(value, float):
            return round(value, 3)
        return value

    def file_evidence(self, investigation_id: str, tool: str, args: dict, result: Any) -> str:
        content = {"tool": tool, "args": args, "result": result, "at": time.time()}
        with self.connect() as conn:
            row = conn.execute(
                "INSERT INTO evidence.items (dept, investigation_id, content) VALUES (%s, %s, %s) "
                "RETURNING evidence_id",
                (self.dept, investigation_id, Jsonb(json.loads(json.dumps(content, default=str))))).fetchone()
        return f"{self.dept}-ev-{row[0]}"

    def log_event(self, investigation_id: str, tool: str, status: str) -> None:
        """Operational log: which tool ran, never its arguments or results."""
        with self.connect() as conn:
            conn.execute("INSERT INTO eventlog.events (investigation_id, kind, tool_name, status) "
                         "VALUES (%s, 'tool_call', %s, %s)", (investigation_id, tool, status))

    def respond(self, ctx, tool: str, args: dict, result: Any) -> dict:
        """Minimize a tool result, file it as evidence, and return it with its evidence id."""
        investigation_id = investigation_from(ctx)
        try:
            safe = self.minimize(result)
        except PrivacyViolation:
            self.log_event(investigation_id, tool, "blocked")
            raise
        evidence_id = self.file_evidence(investigation_id, tool, args, safe)
        self.log_event(investigation_id, tool, "ok")
        return {"evidence_id": evidence_id, **(safe if isinstance(safe, dict) else {"result": safe})}


def investigation_from(ctx) -> str:
    try:
        meta = ctx.request_context.meta or {}
        return str(meta.get(INVESTIGATION_META_KEY) or "adhoc")
    except Exception:
        return "adhoc"


def pct_change(before: Optional[float], after: Optional[float]) -> Optional[float]:
    if before in (None, 0) or after is None:
        return None
    return round((after / before - 1) * 100, 1)


def mean_per_day(total: float, start: int, end: int) -> float:
    return total / max(1, end - start + 1)


# A change counts as "clear" when it is this many standard errors from zero. Tools scan ~100
# segment x metric pairs at once, so the bar is set high to keep chance findings out.
CLEAR_CHANGE_Z = 4.0
# ...or when this many days are each that far outside the baseline range (bursty problems).
# Three, because across ~100 pairs and 20 days one or two such days can happen by chance.
MIN_SPIKE_DAYS = 3


def noise_z(before: List[float], after: List[float]) -> Optional[float]:
    """How many standard errors separate the two periods' daily means (Welch's t).
    Lets an agent tell a real shift from ordinary day-to-day variation."""
    before = [x for x in before if x is not None]
    after = [x for x in after if x is not None]
    if len(before) < 3 or len(after) < 3:
        return None
    mb, ma = sum(before) / len(before), sum(after) / len(after)
    vb = sum((x - mb) ** 2 for x in before) / (len(before) - 1)
    va = sum((x - ma) ** 2 for x in after) / (len(after) - 1)
    se = (vb / len(before) + va / len(after)) ** 0.5
    if se == 0:
        return 0.0 if ma == mb else (99.0 if ma > mb else -99.0)
    return round((ma - mb) / se, 1)


def spike_days(before: List[float], after: List[float], k: float = CLEAR_CHANGE_Z) -> int:
    """Days in the current period more than k baseline standard deviations from the baseline
    mean. Catches problems that come in bursts (a few days of stock-outs) which a comparison
    of averages dilutes. Under normal variation even one such day is very unlikely."""
    before = [x for x in before if x is not None]
    if len(before) < 3:
        return 0
    m = sum(before) / len(before)
    sd = (sum((x - m) ** 2 for x in before) / (len(before) - 1)) ** 0.5
    floor = 0.02 * abs(m) or 1e-9          # a perfectly flat baseline must not make every wiggle a spike
    return sum(1 for x in after if x is not None and abs(x - m) > k * max(sd, floor))
