"""Counterfactual replay: who actually helped?

After a case is settled, its recorded replies are played back with one decision changed at a
time. Every reply is a recording and the board is plain arithmetic, so the replay is exact:
any difference comes from the one change.

  * leave one agent out: how much less sure of the confirmed cause would we have been?
  * change the order: how few of the agents we did ask would have been enough?

Only agents that were asked can be replayed; what an unasked agent would have said is
unknown, and is not guessed.
"""
from __future__ import annotations

from itertools import combinations
from typing import Callable, Dict, List

from mesh.board import Board

Rebuild = Callable[[List[str]], Board]       # agents to include -> the board they would have made


def credits(rebuild: Rebuild, asked: List[str], confirmed: str, claims: Dict[str, int]) -> Dict[str, dict]:
    full = rebuild(asked).confidence().get(confirmed, 0.0)
    out = {}
    for agent in asked:
        without = rebuild([a for a in asked if a != agent]).confidence().get(confirmed, 0.0)
        out[agent] = {"credit": round(full - without, 4), "claims": claims.get(agent, 0)}
    return out


def smallest_team(rebuild: Rebuild, lead: str, asked: List[str], confirmed: str, needed: float) -> List[str]:
    """The fewest of the asked agents that would still have settled on the confirmed cause."""
    peers = [a for a in asked if a != lead]
    for size in range(len(peers) + 1):
        for team in combinations(peers, size):
            top, p = rebuild([lead, *team]).ranked()[0]
            if top == confirmed and p >= needed:
                return [lead, *team]
    return asked
