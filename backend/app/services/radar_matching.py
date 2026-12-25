"""Radar R3: conservative, evidence-grounded event-to-policy matching.

This service consumes validated R2 analysis. It performs no LLM calls and never
interprets a retrieval score as a claim risk or a probability. The existing
retrieval pipeline, chunk manifest and EvidenceBuilder supply all clause facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from app.evidence.builder import EvidenceBuilder
from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.radar import (
    RadarClauseType,
    RadarEventAnalysis,
    RadarInsuranceType,
    RadarMatchEvidenceRecord,
    RadarPolicyMatchRecord,
)
from app.schemas.retrieval import RerankedResult
from app.services.document_chunker import DocumentChunkerService
from app.services.policy_ingestion import read_status
from app.services.policy_storage import PolicyStorage
from app.services.radar_store import RadarAccessError, RadarMatchBusy, RadarMatchStaleError, RadarStore
from app.services.retrieval_pipeline import RetrievalPipeline, build_retrieval_pipeline


_INSURANCE_LABELS: dict[RadarInsuranceType, str] = {
    RadarInsuranceType.CRITICAL_ILLNESS: "重大疾病",
    RadarInsuranceType.MEDICAL: "医疗保险",
    RadarInsuranceType.LIFE: "人寿保险",
    RadarInsuranceType.ANNUITY: "年金保险",
    RadarInsuranceType.ACCIDENT: "意外伤害",
    RadarInsuranceType.AUTO: "机动车保险",
    RadarInsuranceType.PROPERTY: "财产保险",
    RadarInsuranceType.LIABILITY: "责任保险",
    RadarInsuranceType.OTHER: "其他保险",
}
_INSURANCE_ALIASES: dict[RadarInsuranceType, tuple[str, ...]] = {
    RadarInsuranceType.CRITICAL_ILLNESS: ("重大疾病保险", "重大疾病", "重疾险", "重疾"),
    RadarInsuranceType.MEDICAL: ("医疗保险", "医疗险", "医疗费用保险"),
    RadarInsuranceType.LIFE: ("人寿保险", "寿险", "终身寿险", "定期寿险"),
    RadarInsuranceType.ANNUITY: ("年金保险", "年金险"),
    RadarInsuranceType.ACCIDENT: ("意外伤害保险", "意外险", "意外伤害"),
    RadarInsuranceType.AUTO: ("机动车保险", "机动车辆保险", "车险", "机动车交通事故责任强制保险"),
    RadarInsuranceType.PROPERTY: ("财产保险", "家财险"),
    RadarInsuranceType.LIABILITY: ("责任保险", "公众责任险", "雇主责任险"),
    RadarInsuranceType.OTHER: (),
}
_CLAUSE_LABELS: dict[RadarClauseType, str] = {
    RadarClauseType.DISEASE_DEFINITION: "疾病定义",
    RadarClauseType.CLAIM_CONDITION: "理赔条件",
    RadarClauseType.COVERAGE_SCOPE: "保障责任",
    RadarClauseType.EXCLUSION: "责任免除",
    RadarClauseType.WAITING_PERIOD: "等待期",
    RadarClauseType.RENEWAL: "续保条件",
    RadarClauseType.PREMIUM_PAYMENT: "保费缴纳",
    RadarClauseType.SURRENDER: "退保条件",
    RadarClauseType.BENEFIT_AMOUNT: "保险金额",
    RadarClauseType.OTHER: "其他条款",
}
_CLAUSE_ALIASES: dict[RadarClauseType, tuple[str, ...]] = {
    RadarClauseType.DISEASE_DEFINITION: ("重大疾病定义", "疾病定义", "恶性肿瘤定义", "疾病释义"),
    RadarClauseType.CLAIM_CONDITION: ("理赔条件", "给付条件", "保险金给付", "赔付条件", "确诊条件"),
    RadarClauseType.COVERAGE_SCOPE: ("保障责任", "保险责任", "保障范围", "承保范围"),
    RadarClauseType.EXCLUSION: ("责任免除", "免责条款", "不承担给付责任"),
    RadarClauseType.WAITING_PERIOD: ("等待期", "观察期"),
    RadarClauseType.RENEWAL: ("续保条件", "保证续保", "续保"),
    RadarClauseType.PREMIUM_PAYMENT: ("保费缴纳", "保险费缴纳", "交费宽限期", "保费豁免"),
    RadarClauseType.SURRENDER: ("退保条件", "解除合同", "退保", "现金价值"),
    RadarClauseType.BENEFIT_AMOUNT: ("保险金额", "基本保额", "给付金额"),
    RadarClauseType.OTHER: (),
}
_WEAK_TERMS = {"保险", "保单", "合同", "条款", "理赔", "赔付", "责任", "争议", "问题", "权益", "消费者", "公司"}
_SPACE = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class RadarRetrievalIsolationError(RadarAccessError):
    """A retrieval result escaped the requested policy boundary."""


@dataclass(frozen=True)
class RadarMatchingResult:
    """The current R3 decision and contract evidence for R4/R6 consumers."""

    event_id: str
    user_id: str
    policy_id: str
    match_status: str
    match_id: str | None = None
    relevance_level: str | None = None
    matched_topics: list[str] = field(default_factory=list)
    evidences: list[RadarMatchEvidenceRecord] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    query_hits: list[dict[str, Any]] = field(default_factory=list)
    retrieval_metadata: dict[str, Any] = field(default_factory=dict)
    match_reason: str | None = None
    event_input_fingerprint: str | None = None
    match_version: str | None = None


@dataclass(frozen=True)
class RadarPolicyMatchOutcome:
    """A batch scan keeps one policy's failure separate from other results."""

    policy_id: str
    result: RadarMatchingResult | None = None
    error_code: str | None = None


def _clean_term(value: str) -> str:
    return _SPACE.sub(" ", _CONTROL.sub(" ", value)).strip()[:80]


def build_radar_queries(analysis: RadarEventAnalysis, *, max_queries: int = 6) -> list[str]:
    """Construct bounded, distinct short queries from validated R2 fields."""

    if not 1 <= max_queries <= 12:
        raise ValueError("max_queries must be between 1 and 12")
    candidates: list[str] = []
    insurance = _INSURANCE_LABELS.get(analysis.insurance_type) if analysis.insurance_type else None
    clauses = [_CLAUSE_LABELS[item] for item in analysis.clause_types if item != RadarClauseType.OTHER]
    diseases = [_clean_term(item) for item in analysis.disease_terms if _clean_term(item)]
    disputes = [_clean_term(item) for item in analysis.dispute_points if _clean_term(item)]
    keywords = [_clean_term(item) for item in analysis.keywords if _clean_term(item)]
    products = [_clean_term(item) for item in analysis.products if _clean_term(item)]

    for disease in diseases[:2]:
        for clause in clauses[:2] or (["保障责任"] if insurance else []):
            candidates.append(f"{disease} {insurance or ''} {clause}")
    if insurance:
        for clause in clauses[:3] or ["保障责任"]:
            candidates.append(f"{insurance} {clause}")
    for point in disputes[:2]:
        candidates.append(f"{point} {insurance or (clauses[0] if clauses else '')}")
    for keyword in keywords[:2]:
        if keyword not in _WEAK_TERMS:
            candidates.append(f"{keyword} {insurance or (clauses[0] if clauses else '')}")
    for product in products[:1]:
        candidates.append(f"{product} {clauses[0] if clauses else (insurance or '')}")
    # Company names can help recall, but are never a decision signal.
    if clauses and analysis.companies:
        candidates.append(f"{_clean_term(analysis.companies[0])} {clauses[0]}")
    if not candidates and insurance:
        candidates.append(f"{insurance} 保险责任")

    result: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        query = _SPACE.sub(" ", _clean_term(candidate)).strip()
        normalized = query.replace(" ", "")
        if not query or normalized in seen:
            continue
        seen.add(normalized)
        result.append(query)
        if len(result) >= max_queries:
            break
    return result


def _explicit_policy_type(text: str) -> RadarInsuranceType | None:
    """Read an explicit contract category, not a category inferred from a score."""

    prefix = text[:240]
    matches = [kind for kind, aliases in _INSURANCE_ALIASES.items() if any(alias in prefix for alias in aliases)]
    return matches[0] if len(matches) == 1 else None


def _mentioned_categories(text: str) -> set[RadarInsuranceType]:
    return {
        kind for kind, aliases in _INSURANCE_ALIASES.items()
        if any(alias in text for alias in aliases)
    }


def _topic_hits(text: str, analysis: RadarEventAnalysis) -> list[str]:
    return [
        _CLAUSE_LABELS[item]
        for item in analysis.clause_types
        if item != RadarClauseType.OTHER
        and any(alias in text for alias in _CLAUSE_ALIASES[item])
    ]


def _specific_terms(analysis: RadarEventAnalysis) -> list[str]:
    terms = [*analysis.disease_terms, *analysis.dispute_points, *analysis.keywords]
    result: list[str] = []
    generic = [
        *_INSURANCE_LABELS.values(),
        *(alias for aliases in _INSURANCE_ALIASES.values() for alias in aliases),
        *_CLAUSE_LABELS.values(),
        *(alias for aliases in _CLAUSE_ALIASES.values() for alias in aliases),
        "保险", "保单", "合同", "条款", "理赔", "赔付", "责任", "争议", "问题",
        "涉及", "存在", "相关", "可能", "条件", "消费者", "公司",
    ]
    for value in terms:
        term = _clean_term(value)
        if len(term) < 2 or term in _WEAK_TERMS or term in result:
            continue
        remaining = term
        if term not in analysis.disease_terms:
            for word in sorted(set(generic), key=len, reverse=True):
                remaining = remaining.replace(word, "")
        if len(remaining.strip()) < 2:
            continue
        result.append(term)
    return result


def _reason_for_item(item: EvidenceItem, analysis: RadarEventAnalysis) -> tuple[str | None, list[str]]:
    topics = _topic_hits(item.text, analysis)
    diseases = [term for term in analysis.disease_terms if term in item.text]
    if topics and diseases:
        return f"合同第{item.page_start}页原文同时涉及{diseases[0]}和{topics[0]}。", topics
    if topics:
        return f"合同第{item.page_start}页原文涉及{topics[0]}。", topics
    if diseases:
        return f"合同第{item.page_start}页原文提及{diseases[0]}。", []
    return None, []


def _result_from_record(
    record: RadarPolicyMatchRecord,
    evidences: list[RadarMatchEvidenceRecord],
) -> RadarMatchingResult:
    metadata = dict(record.retrieval_metadata)
    return RadarMatchingResult(
        event_id=record.event_id,
        user_id=record.user_id,
        policy_id=record.policy_id,
        match_id=record.match_id,
        match_status=record.match_status.value,
        relevance_level=record.relevance_level,
        matched_topics=list(record.matched_topics),
        evidences=evidences,
        queries=list(metadata.get("queries", [])),
        query_hits=list(record.query_hits),
        retrieval_metadata=metadata,
        match_reason=record.match_reason,
        event_input_fingerprint=record.event_input_fingerprint,
        match_version=record.match_version,
    )


class RadarMatchingService:
    """Match one R2 event against one verified, ready, user-owned policy."""

    def __init__(
        self,
        store: RadarStore,
        *,
        retrieval_pipeline: RetrievalPipeline | None = None,
        evidence_builder: EvidenceBuilder | None = None,
        policy_storage: PolicyStorage | None = None,
        chunker: DocumentChunkerService | None = None,
        status_reader: Callable[[str], dict[str, Any]] | None = None,
        max_queries: int = 6,
        retrieval_top_k: int = 5,
    ) -> None:
        if not 1 <= max_queries <= 12 or not 1 <= retrieval_top_k <= 20:
            raise ValueError("Invalid matching retrieval limits")
        self.store = store
        self._retrieval_pipeline = retrieval_pipeline
        self.evidence_builder = evidence_builder or EvidenceBuilder(max_evidence_items=12)
        self.policy_storage = policy_storage or PolicyStorage()
        self.chunker = chunker or DocumentChunkerService()
        self.status_reader = status_reader or read_status
        self.max_queries = max_queries
        self.retrieval_top_k = retrieval_top_k

    @property
    def retrieval_pipeline(self) -> RetrievalPipeline:
        # Lazy construction avoids loading BGE/Milvus for a rejected policy or
        # a current, already persisted match.
        if self._retrieval_pipeline is None:
            self._retrieval_pipeline = build_retrieval_pipeline()
        return self._retrieval_pipeline

    def _require_ready_owned_policy(self, user_id: str, policy_id: str) -> None:
        if not self.store.auth_store.owns_policy(policy_id, user_id):
            raise RadarAccessError("Policy is not owned by user")
        if not self.policy_storage.exists(policy_id):
            raise RadarAccessError("Policy file is missing or deleted")
        if self.status_reader(policy_id).get("status") != "ready":
            raise RadarAccessError("Policy is not ready")

    def get_current_match(
        self, event_id: str, user_id: str, policy_id: str, *, include_test_data: bool = False
    ) -> RadarMatchingResult | None:
        """R4 read entrypoint; filters stale versions and deleted policies."""

        self._require_ready_owned_policy(user_id, policy_id)
        bundle = self.store.get_current_match_bundle(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        if bundle is None:
            return None
        record, evidences = bundle
        return _result_from_record(record, evidences)

    def match_event_for_policy(
        self, event_id: str, user_id: str, policy_id: str, *, include_test_data: bool = False
    ) -> RadarMatchingResult:
        self._require_ready_owned_policy(user_id, policy_id)
        claim = self.store.claim_policy_match(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        if claim.current is not None:
            bundle = self.store.get_current_match_bundle(
                user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if bundle is None:
                raise RadarMatchStaleError("Current match changed while being read")
            return _result_from_record(*bundle)
        if claim.token is None or claim.event.structured_analysis is None:
            raise RadarMatchStaleError("R2 analysis is not current")

        analysis = claim.event.structured_analysis
        queries = build_radar_queries(analysis, max_queries=self.max_queries)
        metadata: dict[str, Any] = {
            "queries": queries,
            "retrieval_mode": "hybrid",
            "retrieval_score_kind": "hybrid_rrf",
            "relevance_scale": "experimental_rules_not_risk_probability",
            "reranker_fallback": False,
            "invalid_hit_count": 0,
        }
        status = "insufficient_evidence"
        match_reason = "缺少可核验的合同条款证据。"
        relevance_level: str | None = None
        matched_topics: list[str] = []
        final_pack: EvidencePack | None = None
        match_reasons: dict[str, str] = {}
        section_titles: dict[str, str] = {}
        query_hits: list[dict[str, Any]] = []
        isolation_error = False

        try:
            if not queries:
                metadata["error_code"] = "no_usable_query"
            else:
                chunked = self.chunker.load_chunked(policy_id)
                if chunked is None or chunked.policy_id != policy_id or not chunked.chunks:
                    metadata["error_code"] = "missing_chunk_manifest"
                else:
                    manifest = {chunk.chunk_id: chunk for chunk in chunked.chunks if chunk.chunk_id}
                    if len(manifest) != len(chunked.chunks) or chunked.chunk_count != len(chunked.chunks):
                        metadata["error_code"] = "invalid_chunk_manifest"
                    else:
                        hits: dict[str, RerankedResult] = {}
                        hit_queries: dict[str, dict[str, Any]] = {}
                        for query in queries:
                            returned = self.retrieval_pipeline.retrieve_reranked(
                                policy_id, query, mode="hybrid", top_k=self.retrieval_top_k
                            )
                            fallback = bool(getattr(getattr(self.retrieval_pipeline, "reranker", None), "reranker_fallback", False))
                            metadata["reranker_fallback"] = metadata["reranker_fallback"] or fallback
                            for result in returned:
                                if result.policy_id != policy_id:
                                    raise RadarRetrievalIsolationError("Retrieval returned another policy's chunk")
                                original = manifest.get(result.chunk_id)
                                if (
                                    original is None
                                    or original.page_start != result.page_start
                                    or original.page_end != result.page_end
                                    or original.text != result.text
                                    or chunked.source_file != result.source_file
                                ):
                                    metadata["invalid_hit_count"] += 1
                                    continue
                                if result.chunk_id not in hits:
                                    hits[result.chunk_id] = result
                                    hit_queries[result.chunk_id] = {
                                        "chunk_id": result.chunk_id,
                                        "source_file": result.source_file,
                                        "page_start": result.page_start,
                                        "page_end": result.page_end,
                                        "queries": [],
                                        "signals": [],
                                    }
                                hit_queries[result.chunk_id]["queries"].append(query)
                                hit_queries[result.chunk_id]["signals"].append({
                                    "query": query,
                                    "retrieval_rank": result.retrieval_rank,
                                    "retrieval_score": result.retrieval_score,
                                    "rerank_rank": result.rerank_rank,
                                    "reranker_score": result.reranker_score,
                                    "reranker_fallback": fallback,
                                })
                        query_hits = list(hit_queries.values())
                        metadata["valid_hit_count"] = len(hits)
                        if not hits:
                            metadata["error_code"] = "no_verified_hits"
                        else:
                            evidence_pack = self.evidence_builder.build(
                                policy_id, " | ".join(queries), list(hits.values())
                            )
                            status, match_reason, selected_ids, matched_topics = self._decide(
                                analysis,
                                evidence_pack,
                                chunked.chunks[0].text,
                                [chunk.text for chunk in chunked.chunks],
                            )
                            if selected_ids:
                                selected = [hits[chunk_id] for chunk_id in selected_ids]
                                final_pack = self.evidence_builder.build(
                                    policy_id, " | ".join(queries), selected
                                )
                                for item in final_pack.evidences:
                                    reason, _ = _reason_for_item(item, analysis)
                                    match_reasons[item.chunk_id] = reason or match_reason
                                    heading = item.text.splitlines()[0].strip() if item.text else ""
                                    if heading and len(heading) <= 40 and any(
                                        alias in heading
                                        for aliases in _CLAUSE_ALIASES.values() for alias in aliases
                                    ):
                                        section_titles[item.chunk_id] = heading
                            if status in {"matched", "not_matched"} and (
                                final_pack is None or not final_pack.evidences
                            ):
                                status = "insufficient_evidence"
                                match_reason = "证据构建后没有可用的合同原文。"
                                final_pack = None
                                matched_topics = []
                            if status == "matched":
                                # Reranker fallback is mutable provider state,
                                # and neither ranking score is calibrated.
                                relevance_level = "low"
                            elif status == "not_matched":
                                relevance_level = "low"
        except RadarRetrievalIsolationError:
            status = "insufficient_evidence"
            match_reason = "检索结果跨越保单边界，已拒绝本次匹配。"
            final_pack = None
            matched_topics = []
            relevance_level = None
            metadata["error_code"] = "invalid_retrieval_policy"
            isolation_error = True
        except Exception as exc:
            # A single failed policy is recorded as unknown, never as unrelated.
            status = "insufficient_evidence"
            match_reason = "合同检索或证据构建失败，当前无法判断关联。"
            final_pack = None
            matched_topics = []
            relevance_level = None
            metadata["error_code"] = "retrieval_error"
            metadata["error_type"] = type(exc).__name__

        # Recheck file and readiness before the transactional owner/version
        # check in RadarStore.commit_policy_match. No late worker may overwrite
        # a newer event analysis or another claim token.
        self._require_ready_owned_policy(user_id, policy_id)
        record = self.store.commit_policy_match(
            user_id, policy_id, event_id, claim.token, claim.version, status,
            evidence_pack=final_pack if status in {"matched", "not_matched"} else None,
            matched_topics=matched_topics,
            match_reason=match_reason,
            relevance_level=relevance_level,
            query_hits=query_hits,
            retrieval_metadata=metadata,
            match_reasons=match_reasons,
            section_titles=section_titles,
            include_test_data=include_test_data,
        )
        bundle = self.store.get_current_match_bundle(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        if bundle is None:
            raise RadarMatchStaleError("Match changed after being saved")
        if isolation_error:
            raise RadarRetrievalIsolationError("Retrieval returned another policy's chunk")
        return _result_from_record(*bundle)

    @staticmethod
    def _decide(
        analysis: RadarEventAnalysis,
        evidence_pack: EvidencePack,
        document_header: str,
        document_texts: list[str],
    ) -> tuple[str, str, list[str], list[str]]:
        """Rules use explicit category and clause text; scores play no role."""

        items = evidence_pack.evidences
        if not items:
            return "insufficient_evidence", "没有通过页码校验的合同原文。", [], []
        event_type = analysis.insurance_type
        header_type = _explicit_policy_type(document_header)
        retrieved_type = _explicit_policy_type("\n".join(item.text for item in items))
        document_categories = set().union(*(_mentioned_categories(text) for text in document_texts))
        if event_type and event_type != RadarInsuranceType.OTHER:
            event_terms = [*analysis.disease_terms, *_specific_terms(analysis)]
            document_mentions_event_type = event_type in document_categories
            document_mentions_event_terms = any(
                term in text for text in document_texts for term in event_terms
            )
            if (
                header_type and header_type != event_type
                and retrieved_type == header_type
                and not document_mentions_event_type
                and not document_mentions_event_terms
                and document_categories == {header_type}
            ):
                selected = [item.chunk_id for item in items if _explicit_policy_type(item.text) == header_type]
                return (
                    "not_matched",
                    f"合同原文明确为{_INSURANCE_LABELS[header_type]}，与事件险种不一致。",
                    selected,
                    [],
                )
            if header_type and header_type != event_type:
                return "insufficient_evidence", "合同险种与事件不同，但缺少召回的类别原文。", [], []

        topic_to_ids: dict[str, list[str]] = {}
        for item in items:
            for topic in _topic_hits(item.text, analysis):
                topic_to_ids.setdefault(topic, []).append(item.chunk_id)
        found_topics = list(topic_to_ids)
        disease_ids = [
            item.chunk_id for item in items
            if any(term in item.text for term in analysis.disease_terms)
        ]
        specific = _specific_terms(analysis)
        specific_ids = [
            item.chunk_id for item in items
            if any(term in item.text for term in specific)
        ]
        if not found_topics:
            return "insufficient_evidence", "召回原文未覆盖事件所述的具体条款主题。", [], []
        if analysis.disease_terms and not disease_ids:
            return "insufficient_evidence", "合同原文未确认事件涉及的具体疾病。", [], []
        if not analysis.disease_terms and not specific_ids:
            return "insufficient_evidence", "只有通用条款语义相似，缺少具体争议点对应。", [], []

        # A shared insurer, a generic claim clause, or two unrelated chunks
        # cannot establish a substantive match. A single original clause must
        # contain both a concrete event term and a requested clause topic.
        concrete_terms = list(analysis.disease_terms) if analysis.disease_terms else specific
        grounded_items = [
            item for item in items
            if _topic_hits(item.text, analysis)
            and any(term in item.text for term in concrete_terms)
        ]
        if not grounded_items:
            return "insufficient_evidence", "具体事件要素与条款主题未在同一段合同原文中对应。", [], []

        # A valid type signal must come from the policy header or an evidence
        # item. Mere company/product name overlap is deliberately ignored.
        if event_type and event_type != RadarInsuranceType.OTHER:
            single_type_document = header_type == event_type and document_categories == {event_type}
            scoped_items = [
                item for item in grounded_items
                if _mentioned_categories(item.text) == {event_type}
                or (
                    single_type_document
                    and _mentioned_categories(item.text) in (set(), {event_type})
                )
            ]
            if not scoped_items:
                return "insufficient_evidence", "具体条款无法核实属于事件对应的险种。", [], []
            grounded_items = scoped_items

        selected_ids = [item.chunk_id for item in grounded_items]
        matched_topics = list(dict.fromkeys(
            topic for item in grounded_items for topic in _topic_hits(item.text, analysis)
        ))
        if not selected_ids:
            return "insufficient_evidence", "没有支持关联的合同原文。", [], []
        return (
            "matched",
            "合同原文同时支持事件的具体主题与条款对应；仅表示值得阅读，不代表理赔风险或违法认定。",
            selected_ids,
            matched_topics,
        )

    def match_event_for_ready_policies(
        self, event_id: str, user_id: str, *, include_test_data: bool = False
    ) -> list[RadarPolicyMatchOutcome]:
        """R6 orchestration entrypoint; one policy failure cannot erase peers."""

        outcomes: list[RadarPolicyMatchOutcome] = []
        for policy_id in sorted(self.store.auth_store.owned_policy_ids(user_id)):
            try:
                self._require_ready_owned_policy(user_id, policy_id)
            except RadarAccessError:
                continue
            try:
                result = self.match_event_for_policy(
                    event_id, user_id, policy_id, include_test_data=include_test_data
                )
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, result=result))
            except RadarMatchBusy:
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, error_code="busy"))
            except RadarMatchStaleError:
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, error_code="stale_event"))
            except RadarRetrievalIsolationError:
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, error_code="invalid_retrieval_policy"))
            except RadarAccessError:
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, error_code="access_changed"))
            except Exception:
                outcomes.append(RadarPolicyMatchOutcome(policy_id=policy_id, error_code="unexpected"))
        return outcomes
