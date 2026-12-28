"""Runs one incident from alert to verified recovery.

  1. Router   every department runs a plain SQL health check; only unusual ones are woken
              (at least two take part, and others can be invited late)
  2. Lead     Finance, which owns the profit figure, investigates first
  3. Ask      while the board is unsure, ask the woken agent whose answer should separate the
              open causes best (information gain, times trust when learning is on)
  4. Propose  the leading cause becomes a fix for a person to approve
  5. Verify   if profit does not come back, the fix is rolled back, that cause is struck off
              the board and the team keeps going
  6. Learn    the finished case is replayed to see who helped, and the lesson is stored

Agents are reached only through the registry, over A2A, and answer only in typed claims.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from agents.agent import DEPARTMENTS, Incident
from learning.learner import Learner, topic_of
from learning.replay import credits, smallest_team
from sim.causal_map import NODES
from sim.world import FIXES

from .board import Board
from .messages import FeedbackRequest, HealthRequest, IncidentFacts, InvestigateReply, InvestigateRequest
from .registry import AgentUnavailable, Registry
from .store import Store

LEAD = "finance"
MIN_AGENTS = 2
CONFIDENT = 0.85
WORTH_ASKING = 0.05               # do not spend a model call for less information than this
OUTSIDE_TRUST = 0.4               # outside agents' claims cannot be checked against our data
MAX_FIXES = 3

Listener = Callable[[str, str, dict], Awaitable[None]]


@dataclass
class Proposal:
    cause: str
    action: str
    target: Optional[str]
    description: str
    confidence: float

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Totals:
    agent_calls: int = 0
    llm_calls: int = 0
    tokens: int = 0
    model_seconds: float = 0.0
    memory_used: int = 0
    asked: List[str] = field(default_factory=list)


class Investigation:
    def __init__(self, registry: Registry, incident: Incident, profit: tuple, space: str = "live",
                 learner: Optional[Learner] = None, store: Optional[Store] = None,
                 listener: Optional[Listener] = None):
        self.registry, self.space, self.learner = registry, space, learner
        self.store, self.listener = store, listener
        self.facts = IncidentFacts(investigation_id=incident.investigation_id, baseline=incident.baseline,
                                   current=incident.current, profit_before=round(profit[0], 2),
                                   profit_now=round(profit[1], 2))
        self.id = incident.investigation_id
        self.board = Board()
        self.health: Dict[str, dict] = {}
        self.replies: Dict[str, InvestigateReply] = {}
        self.woken: List[str] = []
        self.unavailable: set = set()
        self.totals = Totals()
        self.topic, self.play = "none", None
        self.failed: List[str] = []
        self.proposal: Optional[Proposal] = None
        self.started = time.monotonic()

    # ------------------------------------------------------------------ plumbing
    async def _emit(self, kind: str, actor: str, payload: Any) -> None:
        if self.store:
            self.store.step(self.id, kind, actor, payload)
        if self.listener:
            await self.listener(kind, actor, payload)

    async def _show_board(self) -> None:
        await self._emit("board", "board", {"hypotheses": self.board.view()})

    # ------------------------------------------------------------------ steps
    async def open(self) -> None:
        if self.store:
            self.store.open(self.id, self.space, self.facts.model_dump(mode="json"))
        await self._emit("incident", "monitor", self.facts.model_dump(mode="json"))
        request = HealthRequest(incident=self.facts)
        for dept in DEPARTMENTS:
            try:
                h = await self.registry.ask(dept, request)
            except AgentUnavailable as e:
                self.unavailable.add(dept)
                await self._emit("unavailable", dept, {"reason": str(e)})
                continue
            self.health[dept] = h.model_dump()
            await self._emit("health", dept, self.health[dept])
            if not h.unusual:                # its own data is normal, so its own causes are too
                self.board.rule_out(c for c in self.board.causes if NODES[c][0] == dept)
        up = [d for d in DEPARTMENTS if d in self.health]
        self.woken = [d for d in up if self.health[d]["unusual"] or d == LEAD]
        spare = sorted((d for d in up if d not in self.woken), key=lambda d: -self.health[d]["strength"])
        while len(self.woken) < MIN_AGENTS and spare:
            self.woken.append(spare.pop(0))
        await self._emit("router", "router", {"woken": self.woken, "sleeping": [d for d in up if d not in self.woken]})

    async def _ask(self, name: str, reason: str) -> bool:
        lead_claims = self.replies[LEAD].claims if LEAD in self.replies and name != LEAD else []
        await self._emit("ask", LEAD if name != LEAD else "monitor", {"to": name, "reason": reason})
        self.totals.asked.append(name)
        try:
            reply: InvestigateReply = await self.registry.ask(name, InvestigateRequest(
                incident=self.facts, context=lead_claims, space=self.space if self.learner else None))
        except AgentUnavailable as e:
            self.unavailable.add(name)
            await self._emit("unavailable", name, {"reason": str(e)})
            return False
        reply = self._own_claims_only(name, reply)
        self.replies[name] = reply
        t = self.totals
        t.agent_calls += 1
        t.llm_calls += reply.llm_calls
        t.tokens += reply.tokens
        t.model_seconds += reply.model_seconds
        t.memory_used += reply.used_memory
        if self.store:
            self.store.claims(self.id, name, reply.claims)
        await self._emit("reply", name, reply.model_dump(mode="json"))
        return True

    def _own_claims_only(self, name: str, reply: InvestigateReply) -> InvestigateReply:
        """A claim must cite evidence held by whoever makes it, and only the department that
        measures a cause may rule it out. This stops one agent speaking for another."""
        outside = self.registry.entries[name].outside
        claims = [c.model_copy(update={"evidence_id": f"{name}-ev-{i + 1}"}) for i, c in enumerate(reply.claims)] \
            if outside else [c for c in reply.claims if c.evidence_id.startswith(f"{name}-ev-")]
        ruled_out = [] if outside else [c for c in reply.ruled_out if c != "unknown" and NODES[c][0] == name]
        return reply.model_copy(update={"claims": claims, "ruled_out": ruled_out})

    def _trust(self, name: str) -> float:
        if self.registry.entries[name].outside:
            return OUTSIDE_TRUST
        return self.learner.claim_trust(name) if self.learner and name != LEAD else 1.0

    def _build_board(self, agents: List[str]) -> Board:
        """The board as it would be with only these agents' replies (also used for replays)."""
        board = Board(self._prior)
        board.refuted = set(self.board.refuted)
        for dept, h in self.health.items():
            if not h["unusual"]:
                board.rule_out(c for c in board.causes if NODES[c][0] == dept)
        for name in agents:
            if name in self.replies:
                board.add(name, self.replies[name].claims, self._trust_used.get(name, 1.0))
                board.rule_out(self.replies[name].ruled_out)
        return board

    _prior: Dict[str, float] = {}

    def _rebuild(self) -> None:
        self.board = self._build_board(list(self.replies))

    async def start(self) -> Proposal:
        """Health checks, the lead's own look, then as many questions as it takes."""
        self._trust_used: Dict[str, float] = {}
        await self.open()
        if LEAD in self.health and await self._ask(LEAD, "owns the profit figure, so it leads"):
            self.topic = topic_of(self.replies[LEAD].claims)
            self._trust_used[LEAD] = 1.0
            if self.learner:
                self._prior, self.play = self.learner.prior(self.topic)
                if self.play:
                    await self._emit("playbook", LEAD, {"topic": self.topic, "suggests": self.play})
        self._rebuild()
        await self._show_board()
        return await self._conclude()

    def _choose(self) -> Optional[tuple]:
        """(whom to ask, why), or None when nobody left is worth a question."""
        left = [n for n in self.registry.entries if n not in self.replies and n not in self.unavailable]
        inside = [n for n in left if not self.registry.entries[n].outside]
        gains = {n: self.board.information_gain(n) for n in inside}
        awake = [n for n in inside if n in self.woken]
        short = len(self.replies) < MIN_AGENTS
        top, p = self.board.ranked()[0]
        owner = NODES[top][0]
        if p >= CONFIDENT and not short:
            # sure enough to stop, but only once the leading cause's own department has looked
            return (owner, "confirm the leading cause at its source") if owner in inside else None
        for pool, why in ((awake, "its answer best separates the open causes"),
                          ([n for n in inside if n not in awake], "invited late: the woken agents were not enough")):
            worth = [n for n in pool if gains[n] >= WORTH_ASKING or (short and pool is awake)]
            if worth:
                if self.learner and not self.learner.explore():
                    return max(worth, key=lambda n: gains[n] * (0.5 + self.learner.trust_sample(self.topic, n))), \
                        why + ", weighed by past trust"
                return max(worth, key=lambda n: gains[n]), why
        for n in left:
            if self.registry.entries[n].outside:
                return n, "an outside partner may know more"
        return (max(inside, key=gains.get), "at least two agents must take part") if short and inside else None

    async def _conclude(self) -> Proposal:
        while (choice := self._choose()) is not None:
            name, reason = choice
            self._trust_used[name] = self._trust(name)
            if await self._ask(name, reason):
                self._rebuild()
                await self._show_board()
        cause, p = self.board.ranked()[0]
        action, dim, description = FIXES[cause]
        self.proposal = Proposal(cause, action, self.board.target(cause, dim), description, round(p, 4))
        await self._emit("proposal", LEAD, self.proposal.as_dict())
        if self.store:
            self.store.status(self.id, "awaiting_approval")
        return self.proposal

    # ------------------------------------------------------------------ after a decision
    async def decided(self, approved: bool) -> None:
        await self._emit("decision", "human", {"approved": approved, **self.proposal.as_dict()})
        if self.store:
            self.store.status(self.id, "verifying" if approved else "investigating")

    async def reopen(self, recovery: Optional[dict]) -> Optional[Proposal]:
        """The fix was refused or did not work: strike the cause off and carry on.
        Returns the next proposal, or None when it is time to give up."""
        self.failed.append(self.proposal.cause)
        if recovery is not None:
            await self._emit("recovery", "monitor", recovery)
            await self._emit("rollback", "monitor", self.proposal.as_dict())
        self.board.refute(self.proposal.cause)
        self._rebuild()
        await self._show_board()
        if len(self.failed) >= MAX_FIXES:
            await self.finish(None, None)
            return None
        return await self._conclude()

    async def finish(self, recovery: Optional[dict], confirmed: Optional[str]) -> dict:
        t = self.totals
        outcome = {"resolved": confirmed is not None, "cause": confirmed, "failed": self.failed,
                   "agents": list(self.replies), "woken": self.woken, "topic": self.topic, "play": self.play,
                   "agent_calls": t.agent_calls, "llm_calls": t.llm_calls, "tokens": t.tokens,
                   "model_seconds": round(t.model_seconds, 1), "memory_used": t.memory_used,
                   "seconds": round(time.monotonic() - self.started, 1)}
        if recovery is not None:
            await self._emit("recovery", "monitor", recovery)
        if confirmed:
            outcome.update(await self._learn(confirmed))
        await self._emit("closed", "monitor", outcome)
        if self.store:
            self.store.status(self.id, "resolved" if confirmed else "unresolved", outcome)
        return outcome

    async def _learn(self, confirmed: str) -> dict:
        self.board.refuted.discard(confirmed)
        asked = list(self.replies)
        credit = credits(self._build_board, asked, confirmed, {n: len(r.claims) for n, r in self.replies.items()})
        team = smallest_team(self._build_board, LEAD, asked, confirmed, CONFIDENT)
        await self._emit("replay", "learner", {"credits": credit, "smallest_team": team})
        if self.learner and not self.learner.frozen:
            peers = {n: c for n, c in credit.items() if n != LEAD and not self.registry.entries[n].outside}
            self.learner.learn(self.id, self.topic, confirmed, peers, self.failed)
            for name, reply in self.replies.items():
                if not self.registry.entries[name].outside and reply.signal_found:
                    try:
                        await self.registry.ask(name, FeedbackRequest(
                            investigation_id=self.id, space=self.space, cause=confirmed,
                            helpful=credit[name]["credit"] > 0))
                    except AgentUnavailable:
                        pass                     # it misses one memory; nothing else depends on it
        return {"credits": credit, "smallest_team": team}
