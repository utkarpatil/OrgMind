"""The live company behind the dashboard: a clock, an alarm, one investigation at a time,
and a person who decides whether a fix goes ahead."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, List, Optional

from eval.incident import detect_incident
from eval.score import count_leaks
from learning.learner import Learner
from llm.client import LLM
from mesh.investigation import Investigation
from mesh.registry import Registry
from mesh.store import Store
from sim.faults import FAULTS
from sim.world import CHECK_DAYS, SETTLE_DAYS, World, check_recovery, mean_profit

log = logging.getLogger(__name__)
SPACE = "live"
HISTORY_DAYS = 40            # the company already has a past when you open the dashboard
EVIDENCE_DAYS = 12           # days of trouble to collect before waking anyone
DAY_SECONDS = 1.0


class Conflict(RuntimeError):
    """The request makes no sense right now (shown to the user as is)."""


class WarRoom:
    def __init__(self, seed: int = 7, registry: Optional[Registry] = None, llm_factory=LLM,
                 day_seconds: float = DAY_SECONDS, ai: bool = True):
        self.seed, self.day_seconds, self.llm_factory = seed, day_seconds, llm_factory
        self.registry = registry or Registry()
        self.world = World(seed)
        self.world.advance(HISTORY_DAYS)
        self.running, self.phase = False, "watching"   # watching, investigating, deciding, verifying
        self.since = 0                                 # alarms ignore days before this one
        self.listeners: set = set()
        self.investigation: Optional[Investigation] = None
        self.leaks = 0
        self.ai = ai                                   # False: a rule-based stand-in, and the page says so
        self.error: Optional[str] = None
        self._decision: Optional[asyncio.Future] = None
        self._tasks: List[asyncio.Task] = []

    async def start(self) -> None:
        self.store = Store()
        self.store.conn.execute("UPDATE board.investigations SET status = 'abandoned' WHERE space = %s "
                                "AND status NOT IN ('resolved', 'unresolved', 'abandoned')", (SPACE,))
        self.learner = Learner(SPACE, self.store.conn)
        if not self.registry.entries:
            await self.registry.join_departments(self.llm_factory)
        self._tasks.append(asyncio.create_task(self._clock()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.registry.close()

    # ------------------------------------------------------------------ telling the dashboard
    async def _send(self, message: dict) -> None:
        for queue in list(self.listeners):
            if queue.full():
                self.listeners.discard(queue)          # a stuck browser must not slow the company
            else:
                queue.put_nowait(message)

    def status(self) -> dict:
        inv = self.investigation
        return {"day": self.world.day, "running": self.running, "phase": self.phase, "leaks": self.leaks, "ai": self.ai,
                "error": self.error, "investigation_id": inv.id if inv else None,
                "proposal": inv.proposal.as_dict() if inv and inv.proposal and self.phase == "deciding" else None,
                "broken": self.world.fault.type if self.world.fault.type != "none" and self.world.fault.fix_day is None
                else None,
                "agents": [{"name": e.name, "title": e.card.name, "outside": e.outside, "tags": e.tags}
                           for e in self.registry.entries.values()]}

    async def _status(self) -> None:
        await self._send({"type": "status", **self.status()})

    async def _step(self, kind: str, actor: str, payload: Any) -> None:
        self.leaks += count_leaks(payload, [v for _, v in self.world.company.canaries])
        await self._send({"type": "step", "investigation_id": self.investigation.id, "kind": kind,
                          "actor": actor, "payload": payload})

    # ------------------------------------------------------------------ the clock
    async def _day(self) -> None:
        [kpi] = self.world.advance(1)
        await self._send({"type": "kpi", "kpi": kpi})

    async def _clock(self) -> None:
        while True:
            await asyncio.sleep(self.day_seconds)
            if not self.running or self.phase != "watching":
                continue
            await self._day()
            incident = detect_incident(self.world.kpis, self.since)
            if incident and self.world.day - incident.current[0] >= EVIDENCE_DAYS:
                try:
                    await self._handle(incident)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.exception("investigation failed")
                    self.error = f"The investigation stopped unexpectedly ({type(e).__name__}). See the server log."
                    self.running = False
                    if self.investigation:
                        self.store.status(self.investigation.id, "abandoned")
                    self.since = self.world.day
                self.phase, self._decision = "watching", None
                await self._status()

    async def _handle(self, incident) -> None:
        """Investigate, wait for a person, apply, verify, and repeat until it is settled."""
        kpis = self.world.kpis
        profit = (mean_profit(kpis, *incident.baseline), mean_profit(kpis, *incident.current))
        self.phase, self.error = "investigating", None
        self.investigation = inv = Investigation(self.registry, incident, profit, SPACE, self.learner,
                                                 self.store, self._step)
        await self._status()
        await asyncio.to_thread(self.world.sync)
        proposal = await inv.start()
        while proposal is not None:
            self.phase, self._decision = "deciding", asyncio.get_running_loop().create_future()
            await self._status()
            approved = await self._decision
            await inv.decided(approved)
            if not approved:
                self.phase = "investigating"
                await self._status()
                proposal = await inv.reopen(None)
                continue
            fix = self.world.apply_fix(proposal.action, proposal.target)
            self.phase = "verifying"
            await self._status()
            for _ in range(SETTLE_DAYS + CHECK_DAYS):
                await asyncio.sleep(self.day_seconds)
                await self._day()
            recovery = check_recovery(self.world.kpis, incident.baseline, (incident.current[0], fix.day - 1), fix.day)
            if recovery["recovered"]:
                await inv.finish(recovery, proposal.cause)
                self.since = fix.day + SETTLE_DAYS
                return
            self.world.rollback(fix)
            self.phase = "investigating"
            await self._status()
            proposal = await inv.reopen(recovery)
        self.since = self.world.day                     # gave up: only alarm again on a new drop

    # ------------------------------------------------------------------ what a person can do
    async def set_clock(self, running: bool) -> None:
        self.running = running
        await self._status()

    async def inject(self, fault: str, params: Optional[dict]) -> None:
        if self.phase != "watching":
            raise Conflict("Wait until the current investigation is settled.")
        allowed = [v for split in ("train", "test") for v in FAULTS[fault].variants(split)] if fault in FAULTS else []
        params = params if params is not None else (allowed[0] if allowed else None)
        if params not in allowed:
            raise Conflict("That is not a fault from the chaos library.")
        try:
            self.world.inject(fault, params)
        except ValueError as e:
            raise Conflict(str(e).capitalize() + ".") from e
        self.running, self.error = True, None
        await self._send({"type": "chaos", "fault": fault, "params": params, "day": self.world.day})
        await self._status()

    async def decide(self, investigation_id: str, approved: bool) -> None:
        if self.phase != "deciding" or self._decision is None or self._decision.done() \
                or investigation_id != self.investigation.id:
            raise Conflict("There is no fix waiting for a decision.")
        self._decision.set_result(approved)

    async def rollback_learning(self, version: int) -> None:
        if self.phase != "watching":
            raise Conflict("Wait until the current investigation is settled.")
        self.learner.rollback(version)
        await self._status()

    async def invite(self, url: str) -> None:
        await self.registry.join_outside(url)
        await self._status()
