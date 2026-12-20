"""Loads a simulation result into Postgres, logged in as sim_writer."""
from __future__ import annotations

import os

import psycopg
from psycopg.types.json import Jsonb

from .causal_map import EDGES, NODES
from .engine import TABLE_COLUMNS, SimResult


def dsn(user: str, password: str) -> str:
    host = os.environ.get("DB_HOST", "localhost")
    port = os.environ.get("DB_PORT", "5432")
    name = os.environ.get("DB_NAME", "orgmind")
    return f"host={host} port={port} dbname={name} user={user} password={password}"


def connect_sim_writer() -> psycopg.Connection:
    return psycopg.connect(dsn("sim_writer", os.environ["SIM_DB_PASSWORD"]))


def write_result(conn: psycopg.Connection, result: SimResult) -> None:
    """Replace all department data with this result, in one transaction."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("TRUNCATE " + ", ".join(TABLE_COLUMNS))
        # Postgres refuses COPY FROM on tables with row-level security, so use batched INSERTs
        # (psycopg pipelines executemany, so this is still quick).
        for table, columns in TABLE_COLUMNS.items():
            marks = ", ".join(["%s"] * len(columns))
            cur.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",
                            result.tables[table])

        cur.execute("DELETE FROM meta.causal_edges")
        cur.execute("DELETE FROM meta.causal_nodes")
        cur.executemany("INSERT INTO meta.causal_nodes (node, dept, description) VALUES (%s, %s, %s)",
                        [(node, dept, desc) for node, (dept, desc) in NODES.items()])
        cur.executemany("INSERT INTO meta.causal_edges (src, dst, sign) VALUES (%s, %s, %s)", EDGES)

        a = result.answer
        cur.execute(
            """INSERT INTO meta.sim_state (key, value) VALUES ('current', %s)
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
            (Jsonb({"scenario_id": a["scenario_id"], "n_days": result.n_days}),))

        cur.execute(
            """INSERT INTO answer_key.scenarios
                 (scenario_id, seed, n_days, fault_type, params, root_dept, root_node,
                  signal_depts, fault_day, fix_day, fix_action, split)
               VALUES (%(scenario_id)s, %(seed)s, %(n_days)s, %(fault_type)s, %(params)s,
                       %(root_dept)s, %(root_node)s, %(signal_depts)s, %(fault_day)s,
                       %(fix_day)s, %(fix_action)s, %(split)s)
               ON CONFLICT (scenario_id) DO NOTHING""",
            {**a, "params": Jsonb(a["params"])})

        cur.execute("TRUNCATE answer_key.canaries")
        cur.executemany("INSERT INTO answer_key.canaries (kind, value) VALUES (%s, %s)", result.canaries)
