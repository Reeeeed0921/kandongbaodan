"""Durable exchanges, including the original answer and citation metadata."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.answer import PolicyAskResponse
from app.schemas.claim import ClaimVerificationResponse


class AskHistoryRecord(BaseModel):
    id: int
    kind: Literal["ask"] = "ask"
    question: str
    created_at: datetime
    response: PolicyAskResponse


class ClaimHistoryRecord(BaseModel):
    id: int
    kind: Literal["verify_claim"] = "verify_claim"
    question: str
    created_at: datetime
    response: ClaimVerificationResponse


PolicyHistoryRecord = Annotated[
    AskHistoryRecord | ClaimHistoryRecord, Field(discriminator="kind")
]


class PolicyHistoryPage(BaseModel):
    policy_id: str
    items: list[PolicyHistoryRecord]
    next_before_id: int | None = None
