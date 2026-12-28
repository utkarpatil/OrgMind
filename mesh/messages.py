"""What agents may say to each other over A2A.

Every message is one of these typed forms; unknown fields are refused. There is no
free-text field, so a message can carry neither a private fact nor an instruction.
"""
from __future__ import annotations

from typing import List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from agents.agent import Incident
from agents.schemas import CauseNode, Claim

INVESTIGATION_ID = r"^inv-[a-z0-9-]{4,40}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IncidentFacts(Strict):
    """The company-level alert, as numbers. Each agent writes its own sentence from them."""
    investigation_id: str = Field(pattern=INVESTIGATION_ID)
    baseline: Tuple[int, int]
    current: Tuple[int, int]
    profit_before: float
    profit_now: float

    def incident(self) -> Incident:
        drop = (1 - self.profit_now / self.profit_before) * 100 if self.profit_before else 0
        return Incident(
            text=(f"Company profit averaged ${self.profit_now:,.0f}/day over days {self.current[0]}-"
                  f"{self.current[1]}, down {drop:.0f}% from ${self.profit_before:,.0f}/day over days "
                  f"{self.baseline[0]}-{self.baseline[1]}. Find out what is driving it."),
            baseline=self.baseline, current=self.current, investigation_id=self.investigation_id)


# ---------------------------------------------------------------------- requests
class HealthRequest(Strict):
    skill: Literal["health_check"] = "health_check"
    incident: IncidentFacts


class InvestigateRequest(Strict):
    skill: Literal["investigate"] = "investigate"
    incident: IncidentFacts
    context: List[Claim] = Field(default_factory=list, max_length=4)
    space: Optional[str] = Field(default=None, pattern=r"^[a-z0-9_-]{1,60}$")


class FeedbackRequest(Strict):
    """How a case ended, once a fix was confirmed by the company's own recovery."""
    skill: Literal["feedback"] = "feedback"
    investigation_id: str = Field(pattern=INVESTIGATION_ID)
    space: str = Field(pattern=r"^[a-z0-9_-]{1,60}$")
    cause: CauseNode
    helpful: bool


Request = Union[HealthRequest, InvestigateRequest, FeedbackRequest]
REQUEST = TypeAdapter(Request)


# ---------------------------------------------------------------------- replies
class HealthReply(Strict):
    unusual: bool
    clear_changes: int = Field(ge=0)
    strength: float = Field(ge=0)


class InvestigateReply(Strict):
    signal_found: bool
    suspected_cause: CauseNode
    confidence: float = Field(ge=0, le=1)
    claims: List[Claim] = Field(max_length=4)
    # possible root causes this agent measures itself and found unchanged
    ruled_out: List[CauseNode] = Field(default_factory=list, max_length=6)
    used_memory: bool = False
    tools_used: List[str] = Field(default_factory=list, max_length=20)
    llm_calls: int = Field(default=0, ge=0)
    tokens: int = Field(default=0, ge=0)
    model_seconds: float = Field(default=0, ge=0)


class FeedbackReply(Strict):
    stored: bool


REPLIES = {"health_check": HealthReply, "investigate": InvestigateReply, "feedback": FeedbackReply}
