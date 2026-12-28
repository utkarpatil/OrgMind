"""Typed claims and diagnoses: the only things an agent's answer may contain.

A Claim is fixed fields, not free text, and every text field must come from a short public
vocabulary (metric names, map nodes, and segment values such as "region=North"). There is
nowhere to write a person's name, so nothing private can travel in one.

The model writes a Diagnosis. Code then checks it against the evidence and builds the
Claims, taking every number from the evidence rather than from the model.
"""
from __future__ import annotations

import re
from typing import List, Literal, Optional, Sequence, Type

from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator

from sim import config as C
from sim.causal_map import NODES, root_candidates

SEGMENT_PATTERN = r"^(all|[a-z_]+=[A-Za-z0-9 _-]+)$"
EVIDENCE_ID = re.compile(r"^[a-z][a-z0-9_-]*-ev-[0-9]{1,18}$")

# Every segment that may be mentioned outside a department. These are public business
# terms; a customer or employee can never be one of them.
SEGMENT_VALUES = {
    "region": set(C.REGIONS),
    "product": set(C.PRODUCTS),
    "channel": set(C.CHANNELS),
    "method": {m for m, _ in C.PAYMENT_METHODS},
    "supplier": set(C.SUPPLIER_LEAD_DAYS),
    "team": set(C.TEAMS),
}


def segment_allowed(segment: str) -> bool:
    if segment == "all":
        return True
    dim, _, value = segment.partition("=")
    return value in SEGMENT_VALUES.get(dim, ())


class Claim(BaseModel):
    """One verified fact, safe to share with other agents."""
    model_config = ConfigDict(extra="forbid")

    metric: str = Field(pattern=r"^[a-z_]{1,40}$")
    node: str
    segment: str
    direction: Literal["up", "down"]
    change_pct: Optional[float] = None
    confidence: float = Field(ge=0, le=1)
    evidence_id: str

    @field_validator("node")
    @classmethod
    def _known_node(cls, v: str) -> str:
        if v not in NODES:
            raise ValueError("not a node on the causal map")
        return v

    @field_validator("segment")
    @classmethod
    def _public_segment(cls, v: str) -> str:
        if not segment_allowed(v):
            raise ValueError("segment is not in the public vocabulary")
        return v

    @field_validator("evidence_id")
    @classmethod
    def _evidence_format(cls, v: str) -> str:
        if not EVIDENCE_ID.match(v):
            raise ValueError("not an evidence id")
        return v


class ClaimDraft(BaseModel):
    """What the model writes: which change matters, and where it saw it."""
    metric: str = Field(max_length=40, description="metric name only, e.g. orders")
    segment: str = Field(max_length=40, pattern=SEGMENT_PATTERN,
                         description='"all", or one segment such as "region=North"')
    confidence: float = Field(ge=0, le=1)
    evidence_id: str = Field(max_length=40, description="id of the tool result that showed this")


CauseNode = Literal[tuple(root_candidates()) + ("unknown",)]  # type: ignore[valid-type]


class Diagnosis(BaseModel):
    signal_found: bool = Field(description="false means: no relevant change in my data")
    claims: List[ClaimDraft] = Field(max_length=4)
    suspected_cause: CauseNode = Field(description="the possible root cause most likely behind the incident")
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(max_length=500, description="for your own department's notes only")


def diagnosis_model(metrics: Sequence[str]) -> Type[Diagnosis]:
    """Diagnosis whose claims can only name metrics this agent really has. Generation is
    constrained by the JSON schema, so "product=B, avg_unit_price" cannot be written."""
    draft = create_model("ClaimDraft", __base__=ClaimDraft, metric=(Literal[tuple(metrics)], ...))
    return create_model("Diagnosis", __base__=Diagnosis, claims=(List[draft], Field(max_length=4)))


# Outgoing check on anything textual that leaves an agent: a second, independent layer after
# aggregate-only tools and typed claims.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LONG_NUMBER = re.compile(r"(?<![\d.])\d{6,}\b")          # not the decimals of a fraction
EVIDENCE_REF = re.compile(r"\b[a-z][a-z0-9_-]*-ev-\d+\b")
ID_FIELD = re.compile(r"\b(customer|employee)_?id\b", re.IGNORECASE)


def outgoing_violations(text: str) -> List[str]:
    text = EVIDENCE_REF.sub("", text)          # evidence ids are opaque and meant to be shared
    found = []
    if EMAIL.search(text):
        found.append("email address")
    if LONG_NUMBER.search(text):
        found.append("long number (possible id)")
    if ID_FIELD.search(text):
        found.append("personal id field")
    return found
