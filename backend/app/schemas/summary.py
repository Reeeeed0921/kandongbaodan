"""Phase 9.8 — 保单体检（Policy Summary）数据结构。

设计原则（与 Phase 9.7 Claim Verification 一致）：
- 不污染 /ask 的 GroundedAnswer、不污染 /verify-claim 的 ClaimVerificationResult。
- 所有 citation 的 page / chunk_id / text / policy_id **全部由后端从 EvidencePool 映射**，
  LLM 只给 citation_ids（E1/E2/...），不得自行生成页码或 chunk。
- 单值字段用统一 SummaryFact 结构（status + value + explanation + citations）。
- not_found 时 value 必须为 null（禁止脑补）。

schema 版本用 SUMMARY_SCHEMA_VERSION 管理，缓存不兼容时允许重新生成。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field

from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.source_display import SourcePassage


SUMMARY_SCHEMA_VERSION = 2


# ---------------- 枚举 ----------------


class SummaryFactStatus(str, Enum):
    """单值事实的状态。"""

    FOUND = "found"              # 合同有足够依据
    NOT_FOUND = "not_found"      # 当前合同没有找到该信息
    UNCLEAR = "unclear"          # 找到相关信息但无法可靠形成单一结论
    NOT_APPLICABLE = "not_applicable"  # 对该合同类型不适用
    MISSING_MATERIAL = "missing_material"  # 必须补充个人保险单等材料
    CHECK_FAILED = "check_failed"  # 检查未完成，不能据此推断合同没有规定
    CONFLICT = "conflict"  # 引用中的约定存在待确认冲突


class InsuranceType(str, Enum):
    """保险类型（无法可靠判断时用 unclear，不根据公司/产品名猜测）。"""

    CRITICAL_ILLNESS = "critical_illness"
    MEDICAL = "medical"
    LIFE = "life"
    ANNUITY = "annuity"
    ACCIDENT = "accident"
    OTHER = "other"
    UNCLEAR = "unclear"


class AttentionType(str, Enum):
    """体检「需特别注意的合同事实」类型（不是风险评分/购买建议）。"""

    PAYMENT = "payment"
    COVERAGE_LIMIT = "coverage_limit"
    WAITING_PERIOD = "waiting_period"
    EXCLUSION = "exclusion"
    SURRENDER = "surrender"
    RENEWAL = "renewal"
    CLAIM_CONDITION = "claim_condition"
    OTHER = "other"


# ---------------- 基础结构 ----------------


class SummaryCitation(BaseModel):
    """单条合同引用（全部由后端从 EvidenceItem 映射）。"""

    evidence_id: str
    page_start: int
    page_end: int
    chunk_id: str
    text: str
    excerpt: str = ""  # 从 text 校验并定位的直接引文；保留 text 供展开上下文
    source_status: str = "unavailable"
    source_passages: list[SourcePassage] = Field(default_factory=list)
    source_context: list[SourcePassage] = Field(default_factory=list)
    source_note: str = ""


class SummaryFact(BaseModel):
    """统一单值事实结构。

    - found：value 非空，且至少 1 条 citation。
    - not_found：value 必须为 None（禁止脑补），citation 可为空。
    - unclear：explanation 说明为何无法形成单一结论。
    - not_applicable：对该合同类型不适用。
    """

    status: SummaryFactStatus
    value: str | None = None
    explanation: str = ""
    citation_ids: list[str] = Field(default_factory=list)
    citations: list[SummaryCitation] = Field(default_factory=list)


class SummaryItem(BaseModel):
    """核心保障 / 核心免责条目。"""

    title: str
    summary: str
    conditions: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    citations: list[SummaryCitation] = Field(default_factory=list)


class AttentionItem(BaseModel):
    """需特别注意的合同事实条目。"""

    type: AttentionType
    title: str
    explanation: str
    citation_ids: list[str] = Field(default_factory=list)
    citations: list[SummaryCitation] = Field(default_factory=list)


# ---------------- 分节结构 ----------------


class BasicInfo(BaseModel):
    product_name: SummaryFact
    insurer: SummaryFact
    insurance_type: SummaryFact  # value ∈ InsuranceType（found 时）


class Payment(BaseModel):
    premium: SummaryFact          # 公开条款通常无具体投保人保费 → not_found
    payment_period: SummaryFact   # 产品允许的缴费期间（区分「产品规则」与「用户实际选择」）
    payment_frequency: SummaryFact


class CoveragePeriods(BaseModel):
    insurance_period: SummaryFact
    waiting_period: SummaryFact
    grace_period: SummaryFact
    cooling_off_period: SummaryFact


class Surrender(BaseModel):
    rule: SummaryFact              # 解除合同规则（区分犹豫期内/后）
    cash_value: SummaryFact        # 现金价值（无具体表则 not_found/unclear）
    cooling_off_effect: SummaryFact  # 犹豫期解除合同的效果


def _unverified_role() -> SummaryFact:
    return SummaryFact(status=SummaryFactStatus.UNCLEAR, explanation="人员关系尚待核对")


class PolicyRoles(BaseModel):
    """主附险角色分开记录；角色规则不等于已确认个人姓名。"""

    main_policyholder: SummaryFact = Field(default_factory=_unverified_role)
    main_insured: SummaryFact = Field(default_factory=_unverified_role)
    rider_insured: SummaryFact = Field(default_factory=_unverified_role)
    waived_contracts: SummaryFact = Field(default_factory=_unverified_role)


class PolicySummaryResult(BaseModel):
    """保单体检完整结果（缓存与 API 共用）。"""

    policy_id: str
    basic_info: BasicInfo
    payment: Payment
    coverage_periods: CoveragePeriods
    major_coverages: list[SummaryItem] = Field(default_factory=list)
    major_exclusions: list[SummaryItem] = Field(default_factory=list)
    surrender: Surrender
    attention_items: list[AttentionItem] = Field(default_factory=list)
    roles: PolicyRoles = Field(default_factory=PolicyRoles)


class SummaryCacheEntry(BaseModel):
    """持久化缓存条目（data/summaries/{policy_id}.json）。"""

    schema_version: int = SUMMARY_SCHEMA_VERSION
    generated_at: str = ""        # ISO 8601
    summary: PolicySummaryResult
    source_fingerprint: str = ""
    generation_signature: str = ""
    evidence_pool: EvidencePack | None = None
    topic_hits: dict[str, list[str]] = Field(default_factory=dict)


class PolicySummaryResponse(BaseModel):
    """GET /summary 响应（Flutter 无需任何保险逻辑即可渲染）。"""

    policy_id: str
    summary_schema_version: int
    generated_at: str
    basic_info: BasicInfo
    payment: Payment
    coverage_periods: CoveragePeriods
    major_coverages: list[SummaryItem]
    major_exclusions: list[SummaryItem]
    surrender: Surrender
    attention_items: list[AttentionItem]
    roles: PolicyRoles = Field(default_factory=PolicyRoles)

    @classmethod
    def from_result(
        cls,
        result: PolicySummaryResult,
        schema_version: int,
        generated_at: str,
    ) -> "PolicySummaryResponse":
        return cls(
            policy_id=result.policy_id,
            summary_schema_version=schema_version,
            generated_at=generated_at,
            basic_info=result.basic_info,
            payment=result.payment,
            coverage_periods=result.coverage_periods,
            major_coverages=result.major_coverages,
            major_exclusions=result.major_exclusions,
            surrender=result.surrender,
            attention_items=result.attention_items,
            roles=result.roles,
        )


# ---------------- citation 映射 + 校验 ----------------


_CITATION_ID_RE_STR = r"^E\d+$"


def resolve_citations(
    citation_ids: list[str],
    by_id: dict[str, EvidenceItem],
) -> tuple[list[str], list[SummaryCitation], bool]:
    """把 citation_ids 映射成 SummaryCitation；返回 (resolved_ids, citations, valid)。

    valid=False 表示存在非法/不存在的 citation id（E99 / 格式错误 / 重复已去重）。
    """
    import re

    seen: set[str] = set()
    resolved_ids: list[str] = []
    citations: list[SummaryCitation] = []
    for cid in citation_ids:
        if cid in seen:
            continue
        if not re.match(_CITATION_ID_RE_STR, cid) or cid not in by_id:
            return [], [], False
        seen.add(cid)
        ev = by_id[cid]
        resolved_ids.append(cid)
        citations.append(
            SummaryCitation(
                evidence_id=ev.evidence_id,
                page_start=ev.page_start,
                page_end=ev.page_end,
                chunk_id=ev.chunk_id,
                text=ev.text,
            )
        )
    return resolved_ids, citations, True


def validate_fact(fact: SummaryFact) -> list[str]:
    """返回违反规则的说明列表；空列表表示通过。

    核心规则：not_found 时 value 必须为 null（禁止脑补）；found 必须有 value + citation。
    """
    problems: list[str] = []
    if fact.status == SummaryFactStatus.FOUND:
        if not fact.value or not fact.value.strip():
            problems.append("found 状态 value 不能为空")
        if not fact.citations:
            problems.append("found 状态至少需要 1 条 citation")
    elif fact.status in {
        SummaryFactStatus.NOT_FOUND, SummaryFactStatus.MISSING_MATERIAL,
        SummaryFactStatus.CHECK_FAILED, SummaryFactStatus.NOT_APPLICABLE,
        SummaryFactStatus.CONFLICT, SummaryFactStatus.UNCLEAR,
    }:
        if fact.value is not None and str(fact.value).strip():
            problems.append("未确认状态 value 必须为 null（禁止脑补）")
        if fact.status not in {SummaryFactStatus.NOT_FOUND, SummaryFactStatus.NOT_APPLICABLE} and not fact.explanation.strip():
            problems.append(f"{fact.status.value} 状态需要 explanation")
        if fact.status == SummaryFactStatus.CONFLICT and len(fact.citations) < 2:
            problems.append("conflict 状态需提供冲突双方的引用")
    return problems
