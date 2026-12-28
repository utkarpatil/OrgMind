"""The hypothesis board: typed claims in, a computed confidence per possible cause out.

No model decides how sure the team is. Each claim says "this node moved this way". The
causal map says which way each node would move under each possible cause, so every claim
makes some causes more likely and others less. Three things set how much a claim counts:

  * how directly it bears on the cause (seeing the cause itself move is far stronger than
    seeing one of its effects);
  * independence: the same node reported twice by one source counts once;
  * how much the source is trusted.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional

from agents.schemas import Claim
from sim.causal_map import NODES, predicted_directions, root_candidates

OTHER = "something_else"            # keeps the team honest: the map may not cover the cause

# How many times more likely a claim is if the hypothesis is true.
DIRECT = 20.0                       # the cause itself was seen moving
PREDICTED = 3.0                     # an effect moved the way this cause would move it
AMBIGUOUS = 1.2                     # the map allows both directions
UNEXPLAINED = 0.25                  # this cause would not produce this change
CHECKED_NORMAL = 0.1                # the department that measures this cause saw no change
OTHER_FACTOR = 0.6

INCIDENT_NODE = "finance.profit"    # restating the incident is not evidence


@dataclass(frozen=True)
class Evidence:
    source: str
    claim: Claim
    trust: float = 1.0


class Board:
    def __init__(self, prior: Optional[Dict[str, float]] = None):
        self.causes = root_candidates()
        self.predicted = {c: predicted_directions(c) for c in self.causes}
        self.prior = {h: max((prior or {}).get(h, 1.0), 1e-3) for h in self.causes + [OTHER]}
        self.evidence: List[Evidence] = []
        self.normal: set = set()             # causes whose own department found them unchanged
        self.refuted: set = set()            # causes whose fix was tried and did not work

    # ------------------------------------------------------------------ input
    def add(self, source: str, claims: List[Claim], trust: float = 1.0) -> None:
        self.evidence += [Evidence(source, c, trust) for c in claims]

    def rule_out(self, causes) -> None:
        self.normal |= set(causes) & set(self.causes)

    def refute(self, cause: str) -> None:
        self.refuted.add(cause)

    # ------------------------------------------------------------------ scoring
    def _factor(self, cause: str, claim: Claim) -> float:
        if cause == OTHER:
            return OTHER_FACTOR
        expected = self.predicted[cause].get(claim.node, set())
        if claim.direction not in expected:
            return UNEXPLAINED
        if claim.node == cause:
            return DIRECT
        return PREDICTED if len(expected) == 1 else AMBIGUOUS

    def _independent(self, without: Optional[str] = None) -> List[Evidence]:
        kept: Dict[tuple, Evidence] = {}
        for e in self.evidence:
            if e.claim.node != INCIDENT_NODE and e.source != without:
                kept.setdefault((e.source, e.claim.node, e.claim.direction), e)
        return list(kept.values())

    def confidence(self, without: Optional[str] = None) -> Dict[str, float]:
        """Probability of each cause. `without` leaves one source out, to see what it added."""
        logs = {}
        for h in self.causes + [OTHER]:
            if h in self.refuted:
                continue
            score = math.log(self.prior[h])
            for e in self._independent(without):
                score += e.trust * math.log(self._factor(h, e.claim))
            if h in self.normal and (without is None or NODES[h][0] != without):
                score += math.log(CHECKED_NORMAL)
            logs[h] = score
        top = max(logs.values())
        weights = {h: math.exp(s - top) for h, s in logs.items()}
        total = sum(weights.values())
        return {h: w / total for h, w in sorted(weights.items(), key=lambda t: -t[1])}

    def ranked(self, without: Optional[str] = None) -> List[tuple]:
        return [(h, p) for h, p in self.confidence(without).items() if h != OTHER]

    def view(self) -> List[dict]:
        """For the dashboard: each cause with the evidence for and against it."""
        conf = self.confidence()
        out = []
        for h in sorted(self.causes, key=lambda h: -conf.get(h, 0)):
            pro, con = [], []
            for e in self._independent():
                f = self._factor(h, e.claim)
                item = {"source": e.source, "metric": e.claim.metric, "segment": e.claim.segment,
                        "node": e.claim.node, "direction": e.claim.direction,
                        "evidence_id": e.claim.evidence_id, "direct": f == DIRECT}
                if f >= PREDICTED:
                    pro.append(item)
                elif f < 1:
                    con.append(item)
            out.append({"cause": h, "confidence": round(conf.get(h, 0.0), 4), "supporting": pro,
                        "contradicting": con, "found_normal": h in self.normal,
                        "status": "refuted" if h in self.refuted else "open"})
        return out

    # ------------------------------------------------------------------ what to ask next
    def information_gain(self, dept: str) -> float:
        """How much this department's answer should separate the open causes: high when the
        causes it can check directly are neither settled nor hopeless. A small bonus goes to
        the department that can confirm the current favourite."""
        conf = self.confidence()
        p = sum(v for h, v in conf.items() if h != OTHER and NODES[h][0] == dept)
        if p <= 0 or p >= 1:
            return 0.5 * p
        return -(p * math.log2(p) + (1 - p) * math.log2(1 - p)) + 0.5 * p

    def target(self, cause: str, dim: Optional[str]) -> Optional[str]:
        """Where to aim the fix: the segment in which the cause itself moved the most."""
        if dim is None:
            return None
        hits = [e.claim for e in self.evidence if e.claim.node == cause and e.claim.segment.startswith(dim + "=")]
        if not hits:
            return None
        best = max(hits, key=lambda c: abs(c.change_pct or 0))
        return best.segment.split("=", 1)[1]
