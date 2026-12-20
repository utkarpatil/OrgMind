"""Typed claims and diagnoses: the only things an agent's answer may contain.

Claims are fixed fields (metric, segment, change, period, confidence, evidence id), not free
text, so personal details have nowhere to go. The causal-map node an agent blames must be
one of the map's possible root causes (nodes nothing else feeds into), which the JSON schema
itself enforces during generation: an effect such as "orders fell" can never be the answer.
"""
from __future__ import annotations

import re
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from sim.causal_map import root_candidates

SEGMENT_PATTERN = r"^(all|[a-z_]+=[A-Za-z0-9 _-]+)$"


class Claim(BaseModel):
    metric: str = Field(max_length=40, description="metric name, e.g. orders or cancel_rate")
    segment: str = Field(max_length=40, pattern=SEGMENT_PATTERN,
                         description='"all", or one segment such as "region=North" or "product=A"')
    change_pct: Optional[float] = Field(description="percentage change, current vs baseline")
    period: str = Field(max_length=40, description='e.g. "days 40-59 vs 26-39"')
    confidence: float = Field(ge=0, le=1)
    evidence_id: str = Field(max_length=40, description="evidence_id returned by the tool that showed this")


CauseNode = Literal[tuple(root_candidates()) + ("unknown",)]  # type: ignore[valid-type]


class Diagnosis(BaseModel):
    signal_found: bool = Field(description="false means: no relevant change in my department's data")
    claims: List[Claim] = Field(max_length=4)
    suspected_cause: CauseNode = Field(description="the possible root cause most likely behind the incident")
    cause_in_my_department: bool
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(max_length=500)


# Outgoing check: blocks emails, long digit runs (ids, account numbers) and personal-id fields
# before anything leaves an agent. A second, independent layer after aggregate-only tools.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_NUMBER = re.compile(r"\b\d{6,}\b")
ID_FIELD = re.compile(r"\b(customer|employee)_?id\b", re.IGNORECASE)


def outgoing_violations(text: str) -> List[str]:
    found = []
    if EMAIL.search(text):
        found.append("email address")
    if LONG_NUMBER.search(text):
        found.append("long number (possible id)")
    if ID_FIELD.search(text):
        found.append("personal id field")
    return found
