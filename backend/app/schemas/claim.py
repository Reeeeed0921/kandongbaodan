"""Phase 9.7 — 销售说法核查（Claim Verification）数据结构。

设计原则：
- 不污染现有 GroundedAnswer / AnswerCitation（/ask 契约保持不变）。
- Citation 的 page / chunk_id / text / policy_id **全部来自 EvidencePack**，
  LLM 只能给出 evidence_id（如 E1），不得自行生成页码或 chunk。
- verdict 一致性由后端规则强制（item 6），不依赖模型自觉遵守。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator

from app.schemas.evidence import EvidencePack


# ---------------- Enum（item 1/2/3）----------------


class ClaimVerdict(str, Enum):
    """销售说法核查结论。

    not_found ≠ contradicted：没找到 ≠ 合同明确否定。
    unclear ≠ not_found：unclear 是有相关证据但不足以形成确定结论。
    """

    SUPPORTED = "supported"
    SUPPORTED_WITH_CONDITIONS = "supported_with_conditions"
    PARTIALLY_SUPPORTED = "partially_supported"
    CONTRADICTED = "contradicted"
    NOT_FOUND = "not_found"
    UNCLEAR = "unclear"
    NOT_VERIFIABLE = "not_verifiable"


class ClaimType(str, Enum):
    """说法涉及的合同主题分类。"""

    COVERAGE = "coverage"
    EXCLUSION = "exclusion"
    PREMIUM = "premium"
    PAYMENT_PERIOD = "payment_period"
    INSURANCE_PERIOD = "insurance_period"
    WAITING_PERIOD = "waiting_period"
    GRACE_PERIOD = "grace_period"
    COOLING_OFF_PERIOD = "cooling_off_period"  # 犹豫期 / 冷静期 / free-look period
    BENEFIT_AMOUNT = "benefit_amount"
    SURRENDER = "surrender"
    CASH_VALUE = "cash_value"
    ELIGIBILITY = "eligibility"
    RENEWAL = "renewal"
    TERMINATION = "termination"
    CLAIM_PROCESS = "claim_process"
    OTHER = "other"


class ReasonCode(str, Enum):
    """结论背后的具体合同原因（可为空，不强制每个 verdict 都生成）。"""

    WAITING_PERIOD = "waiting_period"
    GRACE_PERIOD = "grace_period"
    DEDUCTIBLE = "deductible"
    COVERAGE_SCOPE = "coverage_scope"
    EXCLUSION = "exclusion"
    ELIGIBILITY_CONDITION = "eligibility_condition"
    TIME_LIMIT = "time_limit"
    AMOUNT_LIMIT = "amount_limit"
    HOSPITAL_RESTRICTION = "hospital_restriction"
    CASH_VALUE = "cash_value"
    SURRENDER_RULE = "surrender_rule"
    PAYMENT_OBLIGATION = "payment_obligation"
    POLICY_DEFINITION = "policy_definition"
    RENEWAL_CONDITION = "renewal_condition"
    TERMINATION_CONDITION = "termination_condition"
    MISSING_EVIDENCE = "missing_evidence"
    CONFLICTING_CLAUSES = "conflicting_clauses"
    MULTIPLE_CONDITIONS = "multiple_conditions"
    OTHER = "other"


# 需要「至少一条合同 citation」的 verdict
VERDICTS_REQUIRING_CITATION = {
    ClaimVerdict.SUPPORTED,
    ClaimVerdict.SUPPORTED_WITH_CONDITIONS,
    ClaimVerdict.PARTIALLY_SUPPORTED,
    ClaimVerdict.CONTRADICTED,
    ClaimVerdict.UNCLEAR,
}


# ---------------- 请求 / 响应（item 4/5）----------------

MAX_CLAIM_LENGTH = 500


class ClaimVerificationRequest(BaseModel):
    """/verify-claim 请求体。"""

    claim: str = Field(description="待核查的销售说法")

    @field_validator("claim")
    @classmethod
    def _check_claim(cls, v: str) -> str:
        """strip 后非空，且不得超过最大长度（不接受整篇 PDF 文本）。"""
        v = (v or "").strip()
        if not v:
            raise ValueError("claim 不能为空")
        if len(v) > MAX_CLAIM_LENGTH:
            raise ValueError(f"claim 长度不得超过 {MAX_CLAIM_LENGTH} 个字符")
        return v


class ClaimCitation(BaseModel):
    """核查结论中的一条合同引用。

    所有字段均由后端从 EvidencePack 映射；LLM 不参与页码/chunk/text 的生成。
    """

    evidence_id: str
    chunk_id: str
    page_start: int
    page_end: int
    text: str


class ClaimVerificationResult(BaseModel):
    """/verify-claim 响应。"""

    policy_id: str
    claim: str
    claim_type: ClaimType
    verdict: ClaimVerdict
    reason_codes: list[ReasonCode] = Field(default_factory=list)
    explanation: str
    conditions: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    citations: list[ClaimCitation] = Field(default_factory=list)

    @classmethod
    def from_generator(
        cls,
        policy_id: str,
        claim: str,
        claim_type: ClaimType,
        verdict: ClaimVerdict,
        reason_codes: list[ReasonCode],
        explanation: str,
        conditions: list[str],
        citation_ids: list[str],
        pack: EvidencePack,
    ) -> "ClaimVerificationResult":
        """按 citation_ids 从 EvidencePack 程序映射真实引用元数据。"""
        by_id = {ev.evidence_id: ev for ev in pack.evidences}
        resolved: list[ClaimCitation] = []
        seen: set[str] = set()
        for cid in citation_ids:
            if cid in seen:
                continue
            ev = by_id.get(cid)
            if ev is None:
                continue
            seen.add(cid)
            resolved.append(
                ClaimCitation(
                    evidence_id=ev.evidence_id,
                    chunk_id=ev.chunk_id,
                    page_start=ev.page_start,
                    page_end=ev.page_end,
                    text=ev.text,
                )
            )
        return cls(
            policy_id=policy_id,
            claim=claim,
            claim_type=claim_type,
            verdict=verdict,
            reason_codes=reason_codes,
            explanation=explanation,
            conditions=conditions,
            citation_ids=[c.evidence_id for c in resolved],
            citations=resolved,
        )


from app.schemas.source_display import CitationSourceDisplay


class DisplayClaimCitation(ClaimCitation, CitationSourceDisplay):
    """API display fields, separate from the internal verification result."""


class ClaimVerificationResponse(BaseModel):
    """API 响应（与 result 同构，便于前端直接消费）。"""

    policy_id: str
    claim: str
    claim_type: str
    verdict: str
    reason_codes: list[str] = Field(default_factory=list)
    explanation: str
    conditions: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    citations: list[DisplayClaimCitation] = Field(default_factory=list)

    @classmethod
    def from_result(cls, r: ClaimVerificationResult) -> "ClaimVerificationResponse":
        return cls(
            policy_id=r.policy_id,
            claim=r.claim,
            claim_type=r.claim_type.value,
            verdict=r.verdict.value,
            reason_codes=[c.value for c in r.reason_codes],
            explanation=r.explanation,
            conditions=r.conditions,
            citation_ids=r.citation_ids,
            citations=[DisplayClaimCitation.model_validate(c.model_dump()) for c in r.citations],
        )


# ---------------- Verdict 一致性校验（item 6）----------------


def validate_verdict_consistency(
    verdict: ClaimVerdict,
    citation_count: int,
    conditions: list[str],
    explanation: str,
    has_evidence: bool,
) -> list[str]:
    """返回违反规则的说明列表；空列表表示通过。

    规则（item 6）：
    - supported / contradicted：>=1 citation
    - supported_with_conditions：>=1 citation 且 conditions 非空
    - partially_supported：>=1 citation 且 explanation 需说明哪部分成立（要求非空且有一定长度）
    - unclear：必须有相关 evidence（无 evidence 时应为 not_found）
    - not_verifiable：不要求 citation
    - not_found：允许空 citation；不得因「没找到」判 contradicted
    """
    problems: list[str] = []

    if verdict in VERDICTS_REQUIRING_CITATION and citation_count < 1:
        problems.append(f"{verdict.value} 至少需要 1 条有效 citation")

    if verdict == ClaimVerdict.SUPPORTED_WITH_CONDITIONS and not conditions:
        problems.append("supported_with_conditions 必须提供非空 conditions")

    if verdict == ClaimVerdict.PARTIALLY_SUPPORTED:
        if not explanation or len(explanation.strip()) < 10:
            problems.append(
                "partially_supported 的 explanation 必须说明哪些部分成立、哪些未获支持"
            )

    if verdict == ClaimVerdict.UNCLEAR and not has_evidence:
        problems.append("unclear 需要有相关 evidence；无任何 evidence 应判 not_found")

    if not explanation or not explanation.strip():
        problems.append("explanation 不能为空")

    return problems
