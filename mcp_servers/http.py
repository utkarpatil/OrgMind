"""Runs a department MCP server over HTTP, locked to that department's own agent.

Each server has its own bearer token (<DEPT>_MCP_TOKEN). Only that department's agent is
given it, so another agent that finds the server on the network is refused before any tool
runs. The server will not start without a token.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os

from common import env
from mcp_servers.base import Department


def token_env(dept: str) -> str:
    return f"{dept.upper()}_MCP_TOKEN"


class BearerGate:
    """ASGI middleware: refuse any HTTP request without the right token."""

    def __init__(self, app, token: str):
        if not token:
            raise RuntimeError("an MCP server needs a token to run over HTTP")
        self.app, self.expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                body = json.dumps({"error": "not authorised for this department's data"}).encode()
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json")]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def http_app(mcp, dept: str, hosts: list):
    from mcp.server.transport_security import TransportSecuritySettings
    security = TransportSecuritySettings(allowed_hosts=hosts)
    return BearerGate(mcp.streamable_http_app(stateless_http=True, json_response=True,
                                              transport_security=security), env.require(token_env(dept)))


def serve(mcp, dept: Department, default_port: int) -> None:
    import uvicorn
    ap = argparse.ArgumentParser(description=f"Run the {dept.dept} MCP server over Streamable HTTP")
    ap.add_argument("--host", default=os.environ.get("MCP_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=default_port)
    a = ap.parse_args()
    hosts = [f"{h}:{a.port}" for h in ("127.0.0.1", "localhost", f"mcp-{dept.dept}")]
    uvicorn.run(http_app(mcp, dept.dept, hosts), host=a.host, port=a.port, log_level="warning")
