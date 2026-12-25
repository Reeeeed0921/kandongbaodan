"""Radar R1 event input contract and stored data models.

Source verification describes the provenance of an article, not whether an
allegation in it has been established. In particular, complaints and disputes
default to ``unconfirmed`` and are never promoted to confirmed facts here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)


class RadarEventType(str, Enum):
    CLAIM_DISPUTE = "claim_dispute"
    REGULATION = "regulation"
    COMPANY_NOTICE = "company_notice"
    COURT_CASE = "court_case"
    CONSUMER_COMPLAINT = "consumer_complaint"
    MEDIA_REPORT = "media_report"


class RadarSourceVerificationStatus(str, Enum):
    UNVERIFIED = "unverified"
    SOURCE_VERIFIED = "source_verified"
    CORROBORATED = "corroborated"


class RadarAllegationStatus(str, Enum):
    UNCONFIRMED = "unconfirmed"
    CONFIRMED = "confirmed"
    REFUTED = "refuted"
    NOT_APPLICABLE = "not_applicable"


class RadarMatchStatus(str, Enum):
    MATCHED = "matched"
    NOT_MATCHED = "not_matched"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class RadarScanStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL_FAILED = "partial_failed"
    FAILED = "failed"


class RadarPublicationStatus(str, Enum):
    """Human publication review is separate from LLM processing and source verification."""

    PENDING_REVIEW = "pending_review"
    PUBLISHED = "published"
    WITHDRAWN = "withdrawn"


class RadarInsuranceType(str, Enum):
    """Insurance categories extracted from an event, distinct from R1 free text."""

    CRITICAL_ILLNESS = "critical_illness"
    MEDICAL = "medical"
    LIFE = "life"
    ANNUITY = "annuity"
    ACCIDENT = "accident"
    AUTO = "auto"
    PROPERTY = "property"
    LIABILITY = "liability"
    OTHER = "other"


class RadarClauseType(str, Enum):
    """Clause topics to be used by later matching, not matching decisions."""

    DISEASE_DEFINITION = "disease_definition"
    CLAIM_CONDITION = "claim_condition"
    COVERAGE_SCOPE = "coverage_scope"
    EXCLUSION = "exclusion"
    WAITING_PERIOD = "waiting_period"
    RENEWAL = "renewal"
    PREMIUM_PAYMENT = "premium_payment"
    SURRENDER = "surrender"
    BENEFIT_AMOUNT = "benefit_amount"
    OTHER = "other"


class RadarInformationBasis(str, Enum):
    """What kind of finding or allegation the event text actually describes.

    A verified source URL is insufficient to classify a complaint as a formal
    regulatory or judicial finding. The processor must also compare this value
    with the original event type and content before storing model output.
    """

    REGULATORY_FINDING = "regulatory_finding"
    JUDICIAL_FINDING = "judicial_finding"
    CONSUMER_ALLEGATION = "consumer_allegation"
    COMPANY_STATEMENT = "company_statement"
    MEDIA_REPORT = "media_report"
    UNCONFIRMED = "unconfirmed"
    UNKNOWN = "unknown"


_RadarSummary = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=180),
]
_RadarTerm = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80),
]
_RadarImpact = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=240),
]


class RadarEventAnalysis(BaseModel):
    """Validated R2 analysis; provenance remains exclusively in R1 fields.

    The generator must return every key. Unknown facts use null or empty lists,
    and extra keys (especially invented source URLs or dates) are rejected.
    This structure makes no policy matching or legal-liability determination.
    """

    model_config = ConfigDict(extra="forbid")

    summary: _RadarSummary
    insurance_type: RadarInsuranceType | None
    companies: list[_RadarTerm] = Field(strict=True, max_length=20)
    products: list[_RadarTerm] = Field(strict=True, max_length=20)
    disease_terms: list[_RadarTerm] = Field(strict=True, max_length=20)
    clause_types: list[RadarClauseType] = Field(strict=True, max_length=12)
    dispute_points: list[_RadarTerm] = Field(strict=True, max_length=20)
    keywords: list[_RadarTerm] = Field(strict=True, max_length=20)
    consumer_impact: _RadarImpact | None
    information_basis: RadarInformationBasis

    @field_validator(
        "companies", "products", "disease_terms", "clause_types", "dispute_points", "keywords"
    )
    @classmethod
    def _unique_list(cls, value: list) -> list:
        if len(value) != len(set(value)):
            raise ValueError("list entries must not repeat")
        return value


def _utc_aware(value: datetime) -> datetime:
    """Reject timezone-free timestamps and normalize accepted ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone offset")
    return value.astimezone(timezone.utc)


def _explicit_timezone_input(value: object) -> datetime:
    """Only ISO text or datetime objects can express a caller-supplied zone."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp must be ISO 8601 with a timezone offset") from exc
    raise ValueError("timestamp must be ISO 8601 with a timezone offset")


class RadarEventSourceInput(BaseModel):
    """One provenance entry; a URL is an identifier, not a verified source."""

    model_config = ConfigDict(extra="forbid")

    name: str
    url: HttpUrl
    source_type: str
    verification_status: RadarSourceVerificationStatus = RadarSourceVerificationStatus.UNVERIFIED
    published_at: datetime | None = None
    is_primary: bool = False

    @field_validator("name", "source_type")
    @classmethod
    def _nonempty_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be empty")
        return value

    @field_validator("published_at")
    @classmethod
    def _aware_published_at(cls, value: datetime | None) -> datetime | None:
        return _utc_aware(value) if value is not None else None

    @field_validator("published_at", mode="before")
    @classmethod
    def _explicit_published_at(cls, value: object) -> datetime | None:
        return _explicit_timezone_input(value) if value is not None else None


class RadarEventInput(BaseModel):
    """Unified input accepted from controlled local JSON imports."""

    model_config = ConfigDict(extra="forbid")

    external_id: str
    title: str
    content: str
    event_type: RadarEventType
    published_at: datetime
    insurance_type: str | None = None
    keywords: list[str] | None = None
    sources: list[RadarEventSourceInput] = Field(min_length=1)
    is_test_data: StrictBool
    allegation_status: RadarAllegationStatus | None = None

    @field_validator("external_id", "title", "content")
    @classmethod
    def _nonempty_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be empty")
        return value

    @field_validator("insurance_type")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("keywords")
    @classmethod
    def _keywords(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        result: list[str] = []
        for keyword in value:
            keyword = keyword.strip()
            if keyword and keyword not in result:
                result.append(keyword)
        return result

    @field_validator("published_at")
    @classmethod
    def _aware_published_at(cls, value: datetime) -> datetime:
        return _utc_aware(value)

    @field_validator("published_at", mode="before")
    @classmethod
    def _explicit_published_at(cls, value: object) -> datetime:
        return _explicit_timezone_input(value)

    @model_validator(mode="after")
    def _enforce_event_provenance(self) -> RadarEventInput:
        if self.event_type in {RadarEventType.CLAIM_DISPUTE, RadarEventType.CONSUMER_COMPLAINT}:
            if self.allegation_status is None:
                self.allegation_status = RadarAllegationStatus.UNCONFIRMED
        if self.is_test_data:
            if any(
                source.verification_status != RadarSourceVerificationStatus.UNVERIFIED
                for source in self.sources
            ):
                raise ValueError("Mock sources must remain unverified")
        elif any(source.source_type.lower() == "test" for source in self.sources):
            raise ValueError("test sources require is_test_data=true")
        return self


class RadarEventSourceRecord(RadarEventSourceInput):
    """Persisted provenance entry."""

    source_id: str
    event_id: str
    source_reviewed_at: datetime | None = None
    source_reviewed_by: str | None = None

    @field_validator("source_reviewed_at")
    @classmethod
    def _aware_review_time(cls, value: datetime | None) -> datetime | None:
        return _utc_aware(value) if value is not None else None


class RadarEventRecord(RadarEventInput):
    """Persisted event together with its source list."""

    # Database rows include internal bookkeeping such as input_fingerprint.
    model_config = ConfigDict(extra="ignore")

    event_id: str
    summary: str | None = None
    processing_status: str
    publication_status: RadarPublicationStatus = RadarPublicationStatus.PENDING_REVIEW
    reviewed_at: datetime | None = None
    reviewed_by: str | None = None
    structured_analysis: RadarEventAnalysis | None = None
    analysis_input_fingerprint: str | None = None
    processing_error: str | None = None
    processing_attempt_count: int = Field(default=0, ge=0)
    processing_started_at: datetime | None = None
    processing_finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    sources: list[RadarEventSourceRecord] = Field(default_factory=list)

    @field_validator("created_at", "updated_at", "processing_started_at", "processing_finished_at", "reviewed_at")
    @classmethod
    def _aware_record_time(cls, value: datetime | None) -> datetime | None:
        return _utc_aware(value) if value is not None else None


class RadarPolicyMatchRecord(BaseModel):
    """A user-owned event-to-policy matching decision."""

    match_id: str
    user_id: str
    policy_id: str
    event_id: str
    match_status: RadarMatchStatus
    relevance_score: float | None = None
    relevance_level: str | None = None
    match_reason: str | None = None
    event_input_fingerprint: str | None = None
    match_version: str | None = None
    matching_started_at: datetime | None = None
    matched_topics: list[str] = Field(default_factory=list)
    query_hits: list[dict[str, Any]] = Field(default_factory=list)
    retrieval_metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", "matching_started_at")
    @classmethod
    def _aware_record_time(cls, value: datetime | None) -> datetime | None:
        return _utc_aware(value) if value is not None else None


class RadarMatchEvidenceRecord(BaseModel):
    """Clause evidence attached to one user-owned matching decision."""

    evidence_id: str
    match_id: str
    user_id: str | None = None
    policy_id: str | None = None
    event_id: str | None = None
    chunk_id: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    section_title: str | None = None
    excerpt: str
    match_reason: str | None = None

    @model_validator(mode="after")
    def _page_order(self) -> RadarMatchEvidenceRecord:
        if self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        return self


_RadarExplanationText = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=600),
]
_RadarEvidenceId = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=128),
]


class RadarExplanationClause(BaseModel):
    """A model explanation paired with provenance copied from one R3 evidence row."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: _RadarEvidenceId
    relevance_reason: _RadarExplanationText
    chunk_id: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    section_title: str | None = None
    excerpt: str

    @model_validator(mode="after")
    def _page_order(self) -> RadarExplanationClause:
        if self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        return self


class RadarExplanationContent(BaseModel):
    """The complete, evidence-cited R4 explanation saved for one R3 match.

    Page numbers, excerpts and clause identifiers are copied from R3 evidence
    and checked again by RadarStore before commit. The LLM must only supply
    explanatory prose and evidence IDs through its separate strict contract.
    """

    model_config = ConfigDict(extra="forbid")

    event_summary: _RadarExplanationText
    association_reason: _RadarExplanationText
    association_evidence_ids: list[_RadarEvidenceId] = Field(min_length=1, max_length=12)
    similar_clauses: list[RadarExplanationClause] = Field(min_length=1, max_length=12)
    limitations: list[_RadarExplanationText] = Field(min_length=1, max_length=8)
    action_suggestions: list[_RadarExplanationText] = Field(min_length=1, max_length=8)
    match_status: Literal["matched"]
    relevance_level: str | None
    matched_topics: list[str] = Field(max_length=20)

    @model_validator(mode="after")
    def _unique_citations(self) -> RadarExplanationContent:
        if len(self.association_evidence_ids) != len(set(self.association_evidence_ids)):
            raise ValueError("association evidence IDs must be unique")
        clause_ids = [clause.evidence_id for clause in self.similar_clauses]
        if len(clause_ids) != len(set(clause_ids)):
            raise ValueError("similar clause evidence IDs must be unique")
        if not set(self.association_evidence_ids) <= set(clause_ids):
            raise ValueError("association evidence IDs must appear in similar clauses")
        return self


class RadarExplanationRecord(RadarExplanationContent):
    """One completed explanation whose R3 match and evidence are still current."""

    explanation_id: str
    user_id: str
    policy_id: str
    event_id: str
    match_id: str
    match_version: str
    evidence_fingerprint: str
    explanation_version: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime

    @field_validator("created_at", "updated_at", "completed_at")
    @classmethod
    def _aware_explanation_time(cls, value: datetime) -> datetime:
        return _utc_aware(value)


class RadarUserStateRecord(BaseModel):
    """Current read and saved state for one user and event."""

    user_id: str
    event_id: str
    is_read: bool
    is_saved: bool
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def _aware_record_time(cls, value: datetime) -> datetime:
        return _utc_aware(value)


class RadarScanRunStats(BaseModel):
    """Observed work and usage for a planned R6 scan.

    A fallback is also counted as a matched R3 task, so it is separately
    identified when checking whether all planned event-policy pairs ended.
    Token counts are actual provider usage only; missing usage stays unknown.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    scanned_event_count: int = Field(ge=0)
    matched_count: int = Field(ge=0)
    not_matched_count: int = Field(ge=0)
    insufficient_evidence_count: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    explanation_fallback_count: int = Field(default=0, ge=0)
    explanation_pending_count: int = Field(default=0, ge=0)
    duration_ms: int = Field(ge=0)
    llm_request_count: int = Field(ge=0)
    token_usage_status: Literal["available", "unavailable"] = "unavailable"
    llm_prompt_tokens: int | None = Field(default=None, ge=0)
    llm_completion_tokens: int | None = Field(default=None, ge=0)
    llm_total_tokens: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _check_usage_and_fallback(self) -> "RadarScanRunStats":
        if self.explanation_fallback_count > min(self.matched_count, self.failure_count):
            raise ValueError("Explanation fallbacks must be counted as matched failures")
        if self.explanation_pending_count > self.matched_count:
            raise ValueError("Pending explanations must be counted as matched tasks")
        if self.explanation_fallback_count + self.explanation_pending_count > self.matched_count:
            raise ValueError("One match cannot have both fallback and pending explanation")
        tokens = (self.llm_prompt_tokens, self.llm_completion_tokens, self.llm_total_tokens)
        if self.token_usage_status == "unavailable" and any(value is not None for value in tokens):
            raise ValueError("Unavailable token usage cannot contain estimated counts")
        if self.token_usage_status == "available" and (
            self.llm_request_count == 0 or all(value is None for value in tokens)
        ):
            raise ValueError("Available token usage requires a request and provider counts")
        return self


class RadarScanRunRecord(BaseModel):
    """One scan run; absence of a row represents ``never_scanned``."""

    scan_id: str
    user_id: str
    status: RadarScanStatus
    started_at: datetime
    finished_at: datetime | None = None
    error_message: str | None = None
    scanned_policy_count: int = Field(ge=0)
    failed_policy_count: int = Field(ge=0)
    planned_event_count: int | None = Field(default=None, ge=0)
    planned_policy_count: int | None = Field(default=None, ge=0)
    planned_task_count: int | None = Field(default=None, ge=0)
    scanned_event_count: int = Field(default=0, ge=0)
    matched_count: int = Field(default=0, ge=0)
    not_matched_count: int = Field(default=0, ge=0)
    insufficient_evidence_count: int = Field(default=0, ge=0)
    failure_count: int = Field(default=0, ge=0)
    explanation_fallback_count: int = Field(default=0, ge=0)
    explanation_pending_count: int = Field(default=0, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)
    llm_request_count: int = Field(default=0, ge=0)
    token_usage_status: Literal["available", "unavailable"] = "unavailable"
    llm_prompt_tokens: int | None = Field(default=None, ge=0)
    llm_completion_tokens: int | None = Field(default=None, ge=0)
    llm_total_tokens: int | None = Field(default=None, ge=0)

    @field_validator("started_at", "finished_at")
    @classmethod
    def _aware_record_time(cls, value: datetime | None) -> datetime | None:
        return _utc_aware(value) if value is not None else None


__all__ = [
    "RadarAllegationStatus",
    "RadarClauseType",
    "RadarEventAnalysis",
    "RadarEventInput",
    "RadarEventRecord",
    "RadarEventSourceInput",
    "RadarEventSourceRecord",
    "RadarEventType",
    "RadarExplanationClause",
    "RadarExplanationContent",
    "RadarExplanationRecord",
    "RadarInformationBasis",
    "RadarInsuranceType",
    "RadarMatchEvidenceRecord",
    "RadarMatchStatus",
    "RadarPolicyMatchRecord",
    "RadarPublicationStatus",
    "RadarScanRunRecord",
    "RadarScanRunStats",
    "RadarScanStatus",
    "RadarSourceVerificationStatus",
    "RadarUserStateRecord",
]
