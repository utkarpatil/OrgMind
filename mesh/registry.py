"""The office directory: which agents exist, and how to reach them over A2A.

Department agents are found by URL (<DEPT>_AGENT_URL) or run inside this process; both
speak the same protocol through the same client. Outside agents can join at any time by
URL, are marked as such, and are trusted less.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import get_data_parts, new_data_message
from a2a.types import AgentCard, Role, SendMessageRequest, TaskState

from agents.agent import DEPARTMENTS
from common import env
from llm.client import LLM

from .messages import REPLIES

OUTSIDE_LIMIT = 5


class AgentUnavailable(RuntimeError):
    pass


@dataclass
class Entry:
    name: str
    card: AgentCard
    http: httpx.AsyncClient
    outside: bool = False
    tags: List[str] = field(default_factory=list)


class Registry:
    def __init__(self):
        self.entries: Dict[str, Entry] = {}

    # ------------------------------------------------------------------ joining
    async def _add(self, name: str, url: str, http: httpx.AsyncClient, outside: bool) -> Entry:
        card = await A2ACardResolver(http, url).get_agent_card()
        entry = Entry(name, card, http, outside, sorted({t for s in card.skills for t in s.tags}))
        self.entries[name] = entry
        return entry

    async def join_departments(self, llm_factory: Callable[[], LLM] = LLM) -> None:
        from .agent_service import DepartmentService
        for dept in DEPARTMENTS:
            url = env.get(f"{dept.upper()}_AGENT_URL")
            if url:
                token = env.require(f"{dept.upper()}_A2A_TOKEN")
                http = httpx.AsyncClient(timeout=600, headers={"Authorization": f"Bearer {token}"})
            else:
                url = f"http://{dept}.agent/"
                http = httpx.AsyncClient(timeout=600, transport=httpx.ASGITransport(
                    DepartmentService(dept, llm_factory()).app(url)))
            await self._join_when_up(dept, url, http)

    async def _join_when_up(self, dept: str, url: str, http: httpx.AsyncClient, seconds: int = 60) -> None:
        """Containers start in any order, so give an agent a minute to come up."""
        for attempt in range(seconds):
            try:
                await self._add(dept, url, http, outside=False)
                return
            except Exception as e:
                refused = getattr(e, "status_code", None) in (401, 403)
                if refused or attempt == seconds - 1:
                    raise AgentUnavailable(f"the {dept} agent at {url} could not be reached") from e
                await asyncio.sleep(1)

    async def join_outside(self, url: str, http: Optional[httpx.AsyncClient] = None) -> Entry:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("an agent needs an http(s) address")
        if sum(e.outside for e in self.entries.values()) >= OUTSIDE_LIMIT:
            raise ValueError("too many outside agents")
        n = 1 + max([int(k.split("-")[1]) for k in self.entries if k.startswith("partner-")], default=0)
        # we choose the name: an outside agent cannot call itself "finance"
        entry = await self._add(f"partner-{n}", url, http or httpx.AsyncClient(timeout=60), outside=True)
        for iface in entry.card.supported_interfaces:       # it may not point us at another host
            if urlparse(iface.url).hostname != parsed.hostname:
                del self.entries[entry.name]
                raise ValueError("the agent's card points to a different host")
        return entry

    # ------------------------------------------------------------------ talking
    async def ask(self, name: str, request) -> object:
        """Send one typed request as an A2A task and return the validated typed reply."""
        entry = self.entries[name]
        client = ClientFactory(ClientConfig(httpx_client=entry.http)).create(entry.card)
        message = new_data_message(request.model_dump(mode="json"), role=Role.ROLE_USER)
        data, state = None, None
        try:
            async for event in client.send_message(SendMessageRequest(message=message)):
                kind = event.WhichOneof("payload")
                if kind == "artifact_update":
                    data = (get_data_parts(event.artifact_update.artifact.parts) or [None])[0]
                elif kind == "status_update":
                    state = event.status_update.status.state
                elif kind == "task":
                    state = event.task.status.state
                    for artifact in event.task.artifacts:
                        data = (get_data_parts(artifact.parts) or [None])[0]
        except Exception as e:
            raise AgentUnavailable(f"{name} did not answer ({type(e).__name__})") from e
        if state != TaskState.TASK_STATE_COMPLETED or data is None:
            raise AgentUnavailable(f"{name} did not complete the task")
        return REPLIES[request.skill].model_validate(data)        # untrusted until it validates

    async def close(self) -> None:
        for e in self.entries.values():
            await e.http.aclose()
