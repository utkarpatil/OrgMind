"""Synthetic people. Every name here is made up by combining two short lists."""
from __future__ import annotations

import random

FIRST = (
    "Ava", "Ben", "Chen", "Dara", "Eli", "Farah", "Gus", "Hana", "Ines", "Jon",
    "Kira", "Leo", "Maya", "Nico", "Omar", "Pia", "Quinn", "Ravi", "Sara", "Tomas",
    "Uma", "Vik", "Wen", "Xavi", "Yara", "Zane", "Aiko", "Bruno", "Cleo", "Dev",
)
LAST = (
    "Abara", "Brandt", "Castillo", "Dunmore", "Eriksen", "Fontaine", "Garza", "Haddad",
    "Ivanova", "Jansen", "Kowal", "Lindqvist", "Moreau", "Nakamura", "Okafor", "Petrov",
    "Quintero", "Rahman", "Sato", "Tanaka", "Ueda", "Varga", "Whitlock", "Xu", "Yilmaz", "Zielinski",
)


def person_name(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def email_for(name: str, n: int) -> str:
    first, *rest = name.lower().split()
    return f"{first}.{''.join(rest)}{n}@example.com"
