"""Flutter-facing Radar R5 contracts, independent from the persisted R1–R4 rows."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StrictBool, model_validator

from app.schemas.radar import (
    RadarAllegationStatus,
    RadarEventType,
    RadarInformationBasis,
    RadarSourceVerificationStatus,
)
from app.schemas.policy import InsuredPersonInfo
from app.schemas.summary import PolicySummaryResponse


class _APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RadarActionLevel(str, Enum):
    INFO = "info"
    ATTENTION = "attention"
    CHECK = "check"


class RadarOverviewResponse(_APIModel):
    radar_status: Literal["never_scanned", "running", "completed", "partial_failed", "failed"]
    monitored_policy_count: int = Field(ge=0)
    new_related_count: int = Field(ge=0)
    last_scanned_at: datetime | None


class RadarUserStateResponse(_APIModel):
    event_id: str
    is_read: StrictBool
    is_saved: StrictBool
    updated_at: datetime | None


class RadarUserStatePatch(_APIModel):
    is_read: StrictBool | None = None
    is_saved: StrictBool | None = None

    @model_validator(mode="after")
    def _requires_update(self) -> RadarUserStatePatch:
        if not self.model_fields_set or all(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("at least one state field must be supplied")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("state fields cannot be null")
        return self


class RadarRelevanceResponse(_APIModel):
    match_status: Literal["matched"] | None
    level: Literal["low", "medium", "high"] | None
    explanation: str | None
    explanation_status: Literal["available", "pending", "not_applicable"]
    explanation_policy_id: str | None
    matched_topics: list[str]
    limitations: list[str]


class RadarClauseResponse(_APIModel):
    evidence_id: str
    chunk_id: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    section_title: str | None
    excerpt: str
    match_reason: str | None
    relevance_reason: str | None


class RadarFeedPolicyResponse(_APIModel):
    policy_id: str
    relevance_level: Literal["low", "medium", "high"] | None
    matched_topics: list[str]
    clauses: list[RadarClauseResponse] = Field(min_length=1)


class RadarMatchedPolicyResponse(RadarFeedPolicyResponse):
    match_status: Literal["matched"]
    explanation_status: Literal["available", "pending"]
    explanation: str | None
    limitations: list[str]


class RadarSourceResponse(_APIModel):
    source_id: str
    name: str
    url: HttpUrl
    source_type: str
    verification_status: RadarSourceVerificationStatus
    published_at: datetime | None
    is_primary: StrictBool


class RadarVerificationResponse(_APIModel):
    source_status: RadarSourceVerificationStatus
    allegation_status: RadarAllegationStatus | None
    information_basis: RadarInformationBasis | None


class RadarActionResponse(_APIModel):
    level: RadarActionLevel
    guidance: list[str]


class RadarFeedCardResponse(_APIModel):
    id: str
    title: str
    summary: str
    event_type: RadarEventType
    published_at: datetime
    relevance: RadarRelevanceResponse
    verification: RadarVerificationResponse
    matched_policies: list[RadarFeedPolicyResponse]
    action: RadarActionResponse
    user_state: RadarUserStateResponse


class RadarFeedPageResponse(_APIModel):
    tab: Literal["mine", "industry"]
    items: list[RadarFeedCardResponse]
    next_cursor: str | None


class RadarEventDetailResponse(_APIModel):
    id: str
    title: str
    summary: str
    event_type: RadarEventType
    published_at: datetime
    relevance: RadarRelevanceResponse
    matched_policies: list[RadarMatchedPolicyResponse]
    sources: list[RadarSourceResponse]
    verification: RadarVerificationResponse
    action: RadarActionResponse
    user_state: RadarUserStateResponse


class RadarPolicyCoverageResponse(_APIModel):
    title: str
    summary: str


class RadarDiscoveryCheckResponse(_APIModel):
    status: Literal['not_compared', 'processing', 'no_evidence', 'matched', 'partial_failed', 'failed'] = 'not_compared'
    source_count: int = Field(default=0, ge=0)
    checked_count: int = Field(default=0, ge=0)
    matched_count: int = Field(default=0, ge=0)
    not_matched_count: int = Field(default=0, ge=0)
    insufficient_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    last_checked_at: datetime | None = None
    message: str | None = None


class RadarDiscoveryEventResponse(_APIModel):
    policy_id: str
    source_id: str
    title: str
    url: HttpUrl
    site_name: str
    published_on: str | None
    date_basis: str
    event_type: RadarEventType | None
    source_status: Literal['unverified'] = 'unverified'
    evidence_quote: str
    match_reason: str
    matched_topics: list[str]
    clauses: list[RadarClauseResponse] = Field(min_length=1)
    checked_at: datetime


class RadarPolicyResponse(_APIModel):
    policy_id: str
    original_filename: str
    uploaded_at: str
    insured_person: InsuredPersonInfo | None
    status: Literal["uploaded", "processing", "failed", "ready"]
    stage: str | None
    error: str | None
    summary_status: Literal["available", "pending", "not_generated", "unavailable"]
    product_name: str | None
    insurer: str | None
    insurance_type: str | None
    major_coverages: list[RadarPolicyCoverageResponse]
    related_event_count: int = Field(ge=0)
    discovery_check: RadarDiscoveryCheckResponse = Field(default_factory=RadarDiscoveryCheckResponse)
    matched_topics: list[str]


class RadarPolicyListResponse(_APIModel):
    policies: list[RadarPolicyResponse]


class RadarPolicyDetailResponse(_APIModel):
    policy: RadarPolicyResponse
    summary: PolicySummaryResponse | None
    events: list[RadarEventDetailResponse]
    discovery_events: list[RadarDiscoveryEventResponse] = Field(default_factory=list)


__all__ = [
    "RadarActionLevel",
    "RadarOverviewResponse",
    "RadarUserStateResponse",
    "RadarUserStatePatch",
    "RadarRelevanceResponse",
    "RadarClauseResponse",
    "RadarFeedPolicyResponse",
    "RadarMatchedPolicyResponse",
    "RadarSourceResponse",
    "RadarVerificationResponse",
    "RadarActionResponse",
    "RadarFeedCardResponse",
    "RadarFeedPageResponse",
    "RadarEventDetailResponse",
    "RadarPolicyCoverageResponse",
    "RadarPolicyResponse",
    "RadarPolicyListResponse",
    "RadarPolicyDetailResponse",
]
