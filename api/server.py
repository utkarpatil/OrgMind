"""The dashboard's backend.

    python -m api.server          # http://127.0.0.1:8000

It listens on this computer only and answers only pages it served itself: requests from any
other website, or through any other host name, are refused.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlparse

import psycopg
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from common import env
from common.env import ROOT
from sim.causal_map import EDGES, NODES
from sim.db import dsn
from sim.faults import FAULTS

from .warroom import SPACE, Conflict, WarRoom

LOCAL = {"localhost", "127.0.0.1"}
DIST = ROOT / "dashboard" / "dist"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Clock(Body):
    running: bool


class Inject(Body):
    fault: str = Field(max_length=40)
    params: Optional[dict] = None


class Decision(Body):
    investigation_id: str = Field(max_length=60)
    approved: bool


class Invite(Body):
    url: str = Field(max_length=300)


class Rollback(Body):
    version: int


def local_request(headers) -> bool:
    """True if this comes from our own page (or a local tool), not from another website."""
    host = urlparse("//" + headers.get("host", "")).hostname
    origin = headers.get("origin")
    return host in LOCAL and (origin is None or urlparse(origin).hostname in LOCAL)


def read(sql: str, params=()) -> list:
    """Read as the dashboard login, which cannot see any department's data."""
    with psycopg.connect(dsn("dashboard", env.require("DASHBOARD_DB_PASSWORD")), autocommit=True) as conn, \
            conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def create_app(room: Optional[WarRoom] = None) -> FastAPI:
    room = room or WarRoom()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await room.start()
        yield
        await room.stop()

    app = FastAPI(title="OrgMind war room", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.room = room

    @app.middleware("http")
    async def only_local(request, call_next):
        if not local_request(request.headers):
            return JSONResponse({"detail": "This page is only available on this computer."}, 403)
        return await call_next(request)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    # ------------------------------------------------------------------ state
    @app.get("/api/state")
    async def state():
        return {**room.status(), "kpis": room.world.kpis,
                "map": {"nodes": [{"id": n, "dept": d, "label": t} for n, (d, t) in NODES.items()],
                        "edges": [{"src": a, "dst": b, "sign": s} for a, b, s in EDGES]},
                "faults": [{"type": k, "description": c.description,
                            "variants": c.variants("train") + c.variants("test")} for k, c in FAULTS.items()]}

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        if not local_request(socket.headers):
            await socket.close(1008)
            return
        await socket.accept()
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        room.listeners.add(queue)

        async def pump():
            while True:
                await socket.send_json(await queue.get())
        sender = asyncio.create_task(pump())
        try:
            while True:
                await socket.receive_text()             # nothing is expected; this notices a close
        except WebSocketDisconnect:
            pass
        finally:
            room.listeners.discard(queue)
            sender.cancel()

    # ------------------------------------------------------------------ actions
    @app.post("/api/clock")
    async def clock(b: Clock):
        await room.set_clock(b.running)
        return room.status()

    @app.post("/api/inject")
    async def inject(b: Inject):
        await room.inject(b.fault, b.params)
        return room.status()

    @app.post("/api/decision")
    async def decision(b: Decision):
        await room.decide(b.investigation_id, b.approved)
        return {"ok": True}

    @app.post("/api/agents")
    async def invite(b: Invite):
        try:
            await room.invite(b.url)
        except Exception as e:
            raise HTTPException(400, f"Could not add that agent: {e}" if isinstance(e, ValueError)
                                else "No agent answered at that address.") from e
        return room.status()

    @app.post("/api/learning/rollback")
    async def rollback(b: Rollback):
        try:
            await room.rollback_learning(b.version)
        except LookupError as e:
            raise HTTPException(404, "No such version.") from e
        return {"ok": True}

    # ------------------------------------------------------------------ history and learning
    @app.get("/api/investigations")
    def investigations():
        return read("SELECT investigation_id, created_at, status, incident, outcome FROM board.investigations "
                    "WHERE space = %s ORDER BY created_at DESC LIMIT 50", (SPACE,))

    @app.get("/api/investigations/{investigation_id}")
    def timeline(investigation_id: str):
        rows = read("SELECT ts, kind, actor, payload FROM board.timeline WHERE investigation_id = %s "
                    "ORDER BY step_id", (investigation_id,))
        if not rows:
            raise HTTPException(404, "No such investigation.")
        return rows

    @app.get("/api/learning")
    def learning():
        return {"trust": read("SELECT topic, peer, alpha, beta FROM learning.trust WHERE space = %s", (SPACE,)),
                "playbook": read("SELECT topic, cause, wins, losses, status FROM learning.playbook "
                                 "WHERE space = %s ORDER BY wins DESC", (SPACE,)),
                "versions": read("SELECT version, created_at, reason FROM learning.versions WHERE space = %s "
                                 "ORDER BY version DESC LIMIT 10", (SPACE,))}

    @app.get("/api/benchmark")
    def benchmark():
        path = ROOT / "eval" / "results" / "benchmark.json"
        return json.loads(path.read_text()) if path.exists() else None

    @app.get("/api/privacy")
    def privacy():
        attacks = ROOT / "eval" / "results" / "attacks.json"
        [log] = read("SELECT count(*) AS events, count(*) FILTER (WHERE status = 'blocked') AS blocked, "
                     "eventlog.verify_chain() AS broken_at FROM eventlog.events")
        return {**log, "leaks": room.leaks,
                "attacks": json.loads(attacks.read_text()) if attacks.exists() else None,
                "recent": read("SELECT seq, ts, actor, kind, tool_name, decision, status FROM eventlog.events "
                               "ORDER BY seq DESC LIMIT 25")}

    if DIST.exists():
        app.mount("/", StaticFiles(directory=DIST, html=True))
    return app


def main() -> None:
    import uvicorn
    from mesh.run import quiet_logs
    env.load_env()
    quiet_logs()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("API_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-ai", action="store_true", help="use the rule-based stand-in instead of the model")
    a = ap.parse_args()
    factory = {}
    if a.no_ai:
        from llm.client import LLM, LLMConfig
        from llm.fake import RuleClient
        factory = {"llm_factory": lambda: LLM(LLMConfig(model="rules"), client=RuleClient())}
    uvicorn.run(create_app(WarRoom(a.seed, **factory)), host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
