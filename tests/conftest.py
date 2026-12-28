from __future__ import annotations

import os

import pytest

from common.env import load_env

os.environ["DB_NAME"] = "orgmind_test"      # never the live company (scripts/migrate.sh creates it)
load_env()   # on the Mac, read passwords from .env; in Docker they are already set

ROLE_PASSWORD_ENV = {
    "postgres": "POSTGRES_PASSWORD",
    "sim_writer": "SIM_DB_PASSWORD",
    "sales_mcp": "SALES_DB_PASSWORD",
    "finance_mcp": "FINANCE_DB_PASSWORD",
    "ops_mcp": "OPS_DB_PASSWORD",
    "marketing_mcp": "MARKETING_DB_PASSWORD",
    "hr_mcp": "HR_DB_PASSWORD",
    "evaluator": "EVALUATOR_DB_PASSWORD",
    "dashboard": "DASHBOARD_DB_PASSWORD",
    "mesh_service": "MESH_DB_PASSWORD",
}


@pytest.fixture
def connect():
    """connect(role) -> a psycopg connection logged in as that role; skips if no database."""
    psycopg = pytest.importorskip("psycopg")
    from sim.db import dsn

    opened = []

    def _connect(role: str):
        password = os.environ.get(ROLE_PASSWORD_ENV[role])
        if not password:
            pytest.skip(f"{ROLE_PASSWORD_ENV[role]} not set: run inside `docker compose run --rm tools`")
        try:
            conn = psycopg.connect(dsn(role, password), connect_timeout=3)
        except psycopg.OperationalError as e:
            pytest.skip(f"database not reachable: {e}")
        opened.append(conn)
        return conn

    yield _connect
    for conn in opened:
        conn.close()
