"""Writes investigations to the shared board tables, as the mesh_service login.

That login can reach the board and the learning state and nothing else: no department's
data, no evidence contents, no answer key.
"""
from __future__ import annotations

import json
from typing import Any, List, Optional

import psycopg
from psycopg.types.json import Jsonb

from agents.schemas import Claim, outgoing_violations
from common import env
from sim.db import dsn


def connect() -> psycopg.Connection:
    return psycopg.connect(dsn("mesh_service", env.require("MESH_DB_PASSWORD")), autocommit=True)


class Store:
    def __init__(self, conn: Optional[psycopg.Connection] = None):
        self.conn = conn or connect()

    def open(self, investigation_id: str, space: str, incident: dict) -> None:
        self.conn.execute("INSERT INTO board.investigations (investigation_id, space, status, incident) "
                          "VALUES (%s, %s, 'investigating', %s)", (investigation_id, space, Jsonb(incident)))

    def status(self, investigation_id: str, status: str, outcome: Optional[dict] = None) -> None:
        self.conn.execute("UPDATE board.investigations SET status = %s, outcome = coalesce(%s, outcome) "
                          "WHERE investigation_id = %s",
                          (status, Jsonb(outcome) if outcome is not None else None, investigation_id))

    def claims(self, investigation_id: str, source: str, claims: List[Claim]) -> None:
        for c in claims:
            self.conn.execute(
                "INSERT INTO board.claims (investigation_id, source, metric, node, segment, direction, "
                "change_pct, confidence, evidence_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (investigation_id, source, c.metric, c.node, c.segment, c.direction, c.change_pct,
                 c.confidence, c.evidence_id))

    def step(self, investigation_id: str, kind: str, actor: str, payload: Any) -> int:
        if outgoing_violations(json.dumps(payload)):
            payload = {"withheld": "outgoing privacy check"}
        row = self.conn.execute(
            "INSERT INTO board.timeline (investigation_id, kind, actor, payload) VALUES (%s,%s,%s,%s) "
            "RETURNING step_id", (investigation_id, kind, actor, Jsonb(payload))).fetchone()
        self.conn.execute("INSERT INTO eventlog.events (investigation_id, kind, decision, status) "
                          "VALUES (%s, %s, %s, 'ok')", (investigation_id, kind, actor))
        return row[0]
