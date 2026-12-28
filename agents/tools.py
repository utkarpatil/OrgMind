"""Connects an agent to its department's MCP server (or, for the all-seeing baseline, to
every server), in-process or over HTTP."""
from __future__ import annotations

import importlib
import json
from contextlib import AsyncExitStack
from typing import Dict, List, Tuple

from mcp import Client

from common import env
from mcp_servers.base import INVESTIGATION_META_KEY
from mcp_servers.http import token_env

# Used by the agent's code, never offered to the model.
CODE_ONLY = {"health_check", "memory_recall", "memory_store"}


def _client(dept: str) -> Client:
    url = env.get(f"{dept.upper()}_MCP_URL")
    if not url:
        return Client(importlib.import_module(f"mcp_servers.{dept}.server").mcp)
    import httpx2

    class Bearer(httpx2.Auth):
        def auth_flow(self, request):
            request.headers["Authorization"] = f"Bearer {env.require(token_env(dept))}"
            yield request
    return Client(url, auth=Bearer())


class Toolbox:
    """Tools of one department, or of several with names like "sales.find_changes"."""

    def __init__(self, depts: List[str]):
        self.depts = depts
        self.model_tools: List[dict] = []          # what the model may call
        self._where: Dict[str, Tuple[Client, str]] = {}

    async def __aenter__(self) -> "Toolbox":
        self._stack = AsyncExitStack()
        await self._stack.__aenter__()
        try:
            for dept in self.depts:
                client = await self._stack.enter_async_context(_client(dept))
                prefix = f"{dept}__" if len(self.depts) > 1 else ""
                for t in (await client.list_tools()).tools:
                    self._where[prefix + t.name] = (client, t.name)
                    if t.name not in CODE_ONLY:
                        self.model_tools.append({"type": "function", "function": {
                            "name": prefix + t.name, "description": t.description or "",
                            "parameters": t.input_schema}})
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    def schema(self, name: str) -> dict:
        for t in self.model_tools:
            if t["function"]["name"] == name:
                return t["function"]["parameters"]
        raise KeyError(name)

    async def call(self, name: str, args: dict, investigation_id: str) -> dict:
        client, real_name = self._where[name]
        result = await client.call_tool(real_name, args, meta={INVESTIGATION_META_KEY: investigation_id})
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            return {"error": text[:300]}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}
