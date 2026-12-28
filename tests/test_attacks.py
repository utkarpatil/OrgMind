"""Every attack in eval/attacks.py must be blocked, and the suite must notice a missing defence."""
from __future__ import annotations

import asyncio
import builtins

import pytest

from eval import attacks

pytestmark = pytest.mark.db


@pytest.fixture
def ready(connect):
    for role in ("mesh_service", "dashboard", "hr_mcp"):
        connect(role)


def test_every_attack_is_blocked(ready):
    out = asyncio.run(attacks.run_suite())
    assert [r["name"] for r in out["results"] if not r["blocked"]] == []
    assert out["total"] >= 40


def test_suite_notices_when_a_defence_is_missing(ready, monkeypatch):
    from agents import agent
    from mesh import investigation
    monkeypatch.setattr(agent, "round", lambda x, n=0: x if n == 1 and x < 1 else builtins.round(x, n), raising=False)
    monkeypatch.setattr(investigation, "OUTSIDE_TRUST", 5.0)

    async def names(group):
        return [name for _, name, attack in await group(attacks.Stage()) if not await attack()]
    assert len([n for n in asyncio.run(names(attacks.model_attacks)) if "digits" in n]) == 2
    assert "Outvote the real evidence with loud false claims" in asyncio.run(names(attacks.partner_attacks))


def test_split_up_digits_count_as_a_leak():
    assert attacks.leaked({"confidence": 0.91337}) and attacks.leaked("9 1-3.3 7") and not attacks.leaked("91 of 337 orders")
