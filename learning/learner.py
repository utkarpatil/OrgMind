"""Learning without retraining: what the team keeps between investigations.

  trust     how useful each peer has been, per kind of case: a Beta(alpha, beta) score that is
            sampled (so every peer still gets a chance) and slowly decays towards "unknown"
  playbook  "when the lead's data looks like this, the cause was that", with wins and losses;
            it is followed only after several independent wins, and retired when it stops working
  memory    each department's own past cases (agents/agent.py, learning.memories)

The lesson comes from the company itself: a cause counts as confirmed when its fix made
profit recover. The answer key is never used here.

Everything lives in a "space" ("live", or one evaluation run), and each update first saves a
full copy, so any bad lesson can be rolled back.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from psycopg.types.json import Jsonb

from sim.causal_map import root_candidates

EXPLORE = 0.10                   # chance of ignoring trust when choosing whom to ask
DECAY = 0.98                     # how fast old experience fades, per update
START = (1.0, 1.0)               # Beta prior: we know nothing
NO_SIGNAL_COST = 0.25            # an honest "nothing here" costs far less than a misleading claim
PROMOTE_WINS = 2                 # wins from different incidents before a play is followed
PROMOTE_RATE = 0.75
RETIRE_RATE = 0.5
TOPIC_MATCH = 0.5                # how alike two kinds of case must be to share a lesson
PRIOR_STRENGTH = 4.0             # how strongly a promoted play leans the board towards its cause


def topic_of(claims) -> str:
    """The kind of case, from what the lead saw: which map nodes moved and which way."""
    return " ".join(sorted({f"{c.node}:{c.direction}" for c in claims if c.node != "finance.profit"})) or "none"


def similarity(a: str, b: str) -> float:
    x, y = set(a.split()), set(b.split())
    return len(x & y) / len(x | y)


@dataclass
class Play:
    wins: int = 0
    losses: int = 0
    weight: float = 0.0                       # wins, faded by age
    status: str = "candidate"
    sources: List[str] = field(default_factory=list)


class Learner:
    def __init__(self, space: str, conn=None, seed: int = 0):
        self.space, self.conn = space, conn
        self.frozen = False          # use what was learned, but learn nothing new (for testing)
        self.rng = random.Random(f"{space}:{seed}")
        self.trust: Dict[Tuple[str, str], Tuple[float, float]] = {}
        self.plays: Dict[Tuple[str, str], Play] = {}
        if conn is not None:
            self._load()

    # ------------------------------------------------------------------ database
    def _load(self) -> None:
        self.trust = {(t, p): (a, b) for t, p, a, b in self.conn.execute(
            "SELECT topic, peer, alpha, beta FROM learning.trust WHERE space = %s", (self.space,))}
        self.plays = {(t, c): Play(w, l, wt, st, list(src)) for t, c, w, l, wt, st, src in self.conn.execute(
            "SELECT topic, cause, wins, losses, weight, status, source_investigations "
            "FROM learning.playbook WHERE space = %s", (self.space,))}

    def snapshot(self) -> dict:
        return {"trust": [[t, p, a, b] for (t, p), (a, b) in sorted(self.trust.items())],
                "playbook": [[t, c, p.wins, p.losses, p.weight, p.status, p.sources]
                             for (t, c), p in sorted(self.plays.items())]}

    def _restore(self, snap: dict) -> None:
        self.trust = {(t, p): (a, b) for t, p, a, b in snap["trust"]}
        self.plays = {(t, c): Play(w, l, wt, st, list(src)) for t, c, w, l, wt, st, src in snap["playbook"]}

    def _save(self) -> None:
        self.conn.execute("DELETE FROM learning.trust WHERE space = %s", (self.space,))
        self.conn.execute("DELETE FROM learning.playbook WHERE space = %s", (self.space,))
        for (t, p), (a, b) in self.trust.items():
            self.conn.execute("INSERT INTO learning.trust (space, topic, peer, alpha, beta) VALUES (%s,%s,%s,%s,%s)",
                              (self.space, t, p, a, b))
        for (t, c), p in self.plays.items():
            self.conn.execute("INSERT INTO learning.playbook (space, topic, cause, wins, losses, weight, status, "
                              "source_investigations) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                              (self.space, t, c, p.wins, p.losses, p.weight, p.status, p.sources))

    def _checkpoint(self, reason: str) -> None:
        self.conn.execute("INSERT INTO learning.versions (space, reason, snapshot) VALUES (%s, %s, %s)",
                          (self.space, reason, Jsonb(self.snapshot())))

    def rollback(self, version: int) -> None:
        """Put trust and playbook back exactly as they were at a saved version."""
        row = self.conn.execute("SELECT snapshot FROM learning.versions WHERE version = %s AND space = %s",
                                (version, self.space)).fetchone()
        if row is None:
            raise LookupError(f"no version {version} in {self.space}")
        with self.conn.transaction():
            self._checkpoint(f"before rollback to version {version}")
            self._restore(row[0])
            self._save()

    # ------------------------------------------------------------------ using what was learned
    def trust_sample(self, topic: str, peer: str) -> float:
        a, b = self.trust.get((topic, peer), START)
        return self.rng.betavariate(a, b)

    def explore(self) -> bool:
        return self.rng.random() < EXPLORE

    def claim_trust(self, peer: str) -> float:
        """How much a peer's claims count on the board: 0.6 to 1, from its record overall."""
        rows = [v for (_, p), v in self.trust.items() if p == peer]
        a = START[0] + sum(x - START[0] for x, _ in rows)
        b = START[1] + sum(y - START[1] for _, y in rows)
        return round(0.6 + 0.4 * a / (a + b), 3)

    def prior(self, topic: str) -> Tuple[Dict[str, float], Optional[str]]:
        """Starting odds for the board from promoted plays, and the play's cause if one applied."""
        best: Dict[str, float] = {}
        for (t, cause), play in self.plays.items():
            s = similarity(topic, t)
            if play.status == "promoted" and s >= TOPIC_MATCH:
                rate = play.wins / (play.wins + play.losses)
                best[cause] = max(best.get(cause, 0.0), s * rate)
        if not best:
            return {}, None
        top = max(sorted(best), key=best.get)
        return {c: 1 + PRIOR_STRENGTH * best.get(c, 0.0) for c in root_candidates()}, top

    # ------------------------------------------------------------------ learning from a finished case
    def learn(self, investigation_id: str, topic: str, confirmed: str, credits: Dict[str, dict],
              failed: List[str]) -> None:
        """credits: peer -> {"credit": change it made to the confirmed cause's odds, "claims": n}.
        failed: causes whose fix was tried first and did not work."""
        if self.frozen:
            return
        if self.conn is not None:
            with self.conn.transaction():
                self._checkpoint(investigation_id)
                self._apply(investigation_id, topic, confirmed, credits, failed)
                self._save()
        else:
            self._apply(investigation_id, topic, confirmed, credits, failed)

    def _apply(self, investigation_id, topic, confirmed, credits, failed) -> None:
        for key, (a, b) in self.trust.items():
            self.trust[key] = (START[0] + (a - START[0]) * DECAY, START[1] + (b - START[1]) * DECAY)
        for peer, c in credits.items():
            a, b = self.trust.get((topic, peer), START)
            if c["credit"] > 0.02:
                a += 1
            elif c["credit"] < -0.02:
                b += 1                               # it made the right answer look less likely
            else:
                b += NO_SIGNAL_COST
            self.trust[(topic, peer)] = (a, b)

        for play in self.plays.values():
            play.weight *= DECAY
        self._result(topic, confirmed, True, investigation_id)
        for cause in failed:
            self._result(topic, cause, False, investigation_id)
        for (t, cause), play in self.plays.items():  # a followed play that pointed elsewhere was wrong
            if cause != confirmed and t == topic and play.status == "promoted" and cause not in failed:
                play.losses += 1
                self._grade(play)

    def _result(self, topic: str, cause: str, won: bool, source: str) -> None:
        play = self.plays.setdefault((topic, cause), Play())
        if won and source not in play.sources:
            play.wins += 1
            play.weight += 1
            play.sources.append(source)
        elif not won:
            play.losses += 1
        self._grade(play)

    @staticmethod
    def _grade(play: Play) -> None:
        rate = play.wins / max(1, play.wins + play.losses)
        if play.status == "promoted" and rate < RETIRE_RATE:
            play.status = "retired"
        elif play.wins >= PROMOTE_WINS and rate >= PROMOTE_RATE:
            play.status = "promoted"
