"""Radar R4: evidence-cited explanation of an existing R3 match.

Only explanatory prose and evidence IDs come from DeepSeek. Event summaries,
match decisions, pages, excerpts and ownership remain owned by R2/R3 storage.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from app.llm.radar_explanation_deepseek import (
    RadarDeepSeekExplanationGenerator,
    RadarExplanationDraft,
)
from app.schemas.radar import (
    RadarEventRecord,
    RadarExplanationClause,
    RadarExplanationContent,
    RadarExplanationRecord,
)
from app.services.radar_matching import RadarMatchingResult, RadarMatchingService
from app.services.radar_store import RadarAccessError, RadarExplanationStaleError, RadarStore


class RadarExplanationNotEligible(RadarAccessError):
    """R4 is restricted to a current, evidence-backed R3 matched decision."""


class _InvalidDraft(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class RadarExplanationGenerator(Protocol):
    def explain(
        self, event: RadarEventRecord, match: RadarMatchingResult
    ) -> RadarExplanationDraft | dict[str, Any] | str: ...


@dataclass(frozen=True)
class RadarExplanationResult:
    """Generated/cached AI content or an explicitly non-AI failure fallback."""

    status: Literal["generated", "cached", "fallback"]
    content: RadarExplanationContent
    record: RadarExplanationRecord | None = None
    error_code: str | None = None


_PAGE_CLAIM = re.compile(r"第\s*[一二三四五六七八九十百千万零〇0-9]+\s*页|\bpages?\s*\d+", re.I)
_URL_CLAIM = re.compile(r"(?i)(?:https?://|www\.)")
_STRONG_CLAIM = re.compile(
    r"高风险|极高风险|风险概率|风险等级|必然拒赔|确定拒赔|必然赔付|必赔|"
    r"已确认违法|已确认违规|已经违法|已经违规|构成违法|构成违规"
)
_DIRECT_QUOTE = re.compile(r"[“”「」『』«»\"']")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_nonfinite(_value: str) -> None:
    raise ValueError("non-finite JSON value")


def _parse_draft(value: RadarExplanationDraft | dict[str, Any] | str) -> RadarExplanationDraft:
    """Revalidate even Fake LLM results at the service boundary."""

    if isinstance(value, RadarExplanationDraft):
        raw = value.model_dump_json()
    elif isinstance(value, dict):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise _InvalidDraft("invalid_schema") from None
    elif isinstance(value, str):
        raw = value
    else:
        raise _InvalidDraft("invalid_schema")
    try:
        obj = json.loads(raw, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_nonfinite)
    except (TypeError, ValueError):
        raise _InvalidDraft("invalid_json") from None
    if not isinstance(obj, dict):
        raise _InvalidDraft("invalid_schema")
    try:
        draft = RadarExplanationDraft.model_validate_json(raw, strict=True)
    except ValidationError:
        raise _InvalidDraft("invalid_schema") from None
    texts = [
        draft.association_reason,
        *(item.relevance_reason for item in draft.similar_clauses),
        *draft.limitations,
        *draft.action_suggestions,
    ]
    # The model has no authority to introduce a source, page, quotation of
    # contract text, or an upgraded risk/legal finding in free-form prose.
    if any(
        _PAGE_CLAIM.search(text)
        or _URL_CLAIM.search(text)
        or _STRONG_CLAIM.search(text)
        or _DIRECT_QUOTE.search(text)
        for text in texts
    ):
        raise _InvalidDraft("invalid_explanation")
    return draft


def _content_from_record(record: RadarExplanationRecord) -> RadarExplanationContent:
    return RadarExplanationContent.model_validate({
        name: getattr(record, name) for name in RadarExplanationContent.model_fields
    })


def _r3_result_from_claim(claim: Any) -> RadarMatchingResult:
    match = claim.match
    metadata = dict(match.retrieval_metadata)
    return RadarMatchingResult(
        event_id=match.event_id,
        user_id=match.user_id,
        policy_id=match.policy_id,
        match_status=match.match_status.value,
        match_id=match.match_id,
        relevance_level=match.relevance_level,
        matched_topics=list(match.matched_topics),
        evidences=list(claim.evidences),
        queries=list(metadata.get("queries", [])),
        query_hits=list(match.query_hits),
        retrieval_metadata=metadata,
        match_reason=match.match_reason,
        event_input_fingerprint=match.event_input_fingerprint,
        match_version=match.match_version,
    )


def _materialize_content(
    event: RadarEventRecord,
    match: RadarMatchingResult,
    draft: RadarExplanationDraft,
) -> RadarExplanationContent:
    if event.structured_analysis is None:
        raise _InvalidDraft("invalid_explanation")
    by_id = {item.evidence_id: item for item in match.evidences}
    cited_ids = [item.evidence_id for item in draft.similar_clauses]
    if not cited_ids or len(cited_ids) != len(set(cited_ids)) or any(item not in by_id for item in cited_ids):
        raise _InvalidDraft("invalid_citations")

    clauses = [
        RadarExplanationClause(
            evidence_id=reference.evidence_id,
            relevance_reason=reference.relevance_reason,
            chunk_id=by_id[reference.evidence_id].chunk_id,
            page_start=by_id[reference.evidence_id].page_start,
            page_end=by_id[reference.evidence_id].page_end,
            section_title=by_id[reference.evidence_id].section_title,
            excerpt=by_id[reference.evidence_id].excerpt,
        )
        for reference in draft.similar_clauses
    ]
    limitations = list(draft.limitations[:7])
    guardrail = "事件与条款的文本关联不代表实际理赔结论、违法认定或风险概率。"
    if guardrail not in limitations:
        limitations.append(guardrail)
    return RadarExplanationContent(
        event_summary=event.structured_analysis.summary,
        association_reason=draft.association_reason,
        association_evidence_ids=cited_ids,
        similar_clauses=clauses,
        limitations=limitations,
        action_suggestions=list(draft.action_suggestions),
        match_status="matched",
        relevance_level=match.relevance_level,
        matched_topics=list(match.matched_topics),
    )


def _fallback_content(event: RadarEventRecord, match: RadarMatchingResult) -> RadarExplanationContent:
    """Deterministic R3 evidence display when DeepSeek cannot be trusted/used."""

    if event.structured_analysis is None or not match.evidences:
        raise RadarExplanationStaleError("Current R2 summary or R3 evidence is missing")
    evidences = match.evidences[:12]
    return RadarExplanationContent(
        event_summary=event.structured_analysis.summary,
        association_reason="AI 关联解释暂不可用，以下仅展示已经核验的合同证据。",
        association_evidence_ids=[item.evidence_id for item in evidences],
        similar_clauses=[
            RadarExplanationClause(
                evidence_id=item.evidence_id,
                relevance_reason="该条款由现有匹配规则选为合同证据。",
                chunk_id=item.chunk_id,
                page_start=item.page_start,
                page_end=item.page_end,
                section_title=item.section_title,
                excerpt=item.excerpt,
            )
            for item in evidences
        ],
        limitations=["解释生成失败；合同条款关联不代表理赔结论、违法认定或风险概率。"],
        action_suggestions=["请查看所列合同原文；如需确认保障责任，可咨询保险公司。"],
        match_status="matched",
        relevance_level=match.relevance_level,
        matched_topics=list(match.matched_topics),
    )


def _safe_error_code(exc: Exception) -> str:
    if isinstance(exc, _InvalidDraft):
        return exc.reason
    reason = getattr(exc, "reason", None)
    if reason == "invalid_citation":
        return "invalid_citations"
    if reason == "unsupported_claim":
        return "invalid_explanation"
    if reason in {"timeout", "network", "invalid_json", "invalid_schema", "invalid_citations", "invalid_explanation"}:
        return reason
    if reason in {"request_failed", "api_error"}:
        return "api_error"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, ConnectionError):
        return "network"
    if isinstance(exc, ValidationError):
        return "invalid_explanation"
    return "unexpected"


class RadarExplanationService:
    """R4 entrypoint for R5: explain only a current, accessible R3 match."""

    def __init__(
        self,
        store: RadarStore,
        matching_service: RadarMatchingService,
        *,
        generator: RadarExplanationGenerator | None = None,
    ) -> None:
        if matching_service.store.path != store.path:
            raise ValueError("Explanation and matching must use the same RadarStore database")
        self.store = store
        self.matching_service = matching_service
        self._generator = generator

    @property
    def generator(self) -> RadarExplanationGenerator:
        if self._generator is None:
            self._generator = RadarDeepSeekExplanationGenerator()
        return self._generator

    def get_current_explanation(
        self, event_id: str, user_id: str, policy_id: str, *, include_test_data: bool = False
    ) -> RadarExplanationRecord | None:
        match = self.matching_service.get_current_match(
            event_id, user_id, policy_id, include_test_data=include_test_data
        )
        if match is None or match.match_status != "matched" or not match.evidences:
            return None
        return self.store.get_current_match_explanation(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )

    def explain_match(
        self, event_id: str, user_id: str, policy_id: str, *, include_test_data: bool = False
    ) -> RadarExplanationResult:
        # The R3 service checks the original upload, ready state and AuthStore
        # ownership. The R4 claim and completion recheck database ownership.
        match = self.matching_service.get_current_match(
            event_id, user_id, policy_id, include_test_data=include_test_data
        )
        if match is None or match.match_status != "matched" or not match.evidences:
            raise RadarExplanationNotEligible("A current evidence-backed matched policy is required")

        claim = self.store.claim_match_explanation(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        if claim.current is not None:
            return RadarExplanationResult(
                status="cached",
                content=_content_from_record(claim.current),
                record=claim.current,
            )
        if claim.token is None:
            raise RadarExplanationStaleError("Explanation claim is no longer current")
        event = claim.event
        if event.structured_analysis is None:
            raise RadarExplanationStaleError("Current event analysis is missing")
        claimed_match = _r3_result_from_claim(claim)
        if claimed_match.match_status != "matched" or not claimed_match.evidences:
            raise RadarExplanationNotEligible("The claimed R3 match has no evidence")

        try:
            output = self.generator.explain(event, claimed_match)
            draft = _parse_draft(output)
            content = _materialize_content(event, claimed_match, draft)
            # Detect physical policy deletion/ready changes immediately before
            # the store's transactional match/evidence/version check.
            current = self.matching_service.get_current_match(
                event_id, user_id, policy_id, include_test_data=include_test_data
            )
            if current is None or current.match_version != claimed_match.match_version:
                raise RadarExplanationStaleError("R3 match changed while explaining")
            if {item.evidence_id for item in current.evidences} != {
                item.evidence_id for item in claimed_match.evidences
            }:
                raise RadarExplanationStaleError("R3 evidence changed while explaining")
            record = self.store.complete_match_explanation(
                user_id, policy_id, event_id, claim.token, claim.version, content,
                include_test_data=include_test_data,
            )
        except RadarAccessError:
            raise
        except Exception as exc:
            error_code = _safe_error_code(exc)
            # This operation itself rejects stale claim tokens and changed R3
            # evidence. It never stores raw model/error text or credentials.
            self.store.fail_match_explanation(
                user_id, policy_id, event_id, claim.token, claim.version, error_code,
                include_test_data=include_test_data,
            )
            current = self.matching_service.get_current_match(
                event_id, user_id, policy_id, include_test_data=include_test_data
            )
            if current is None or current.match_version != claimed_match.match_version:
                raise RadarExplanationStaleError("R3 match changed while explaining") from None
            return RadarExplanationResult(
                status="fallback",
                content=_fallback_content(event, current),
                error_code=error_code,
            )
        return RadarExplanationResult(
            status="generated",
            content=_content_from_record(record),
            record=record,
        )
