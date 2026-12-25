"""Pure R1–R4 to Radar R5 response mapping.

The caller supplies only current, authorized R3 matches and R4 explanations.
This module does no database, retrieval, network, or LLM work. Contract clause
identity, page and excerpt always come from R3; R4 contributes prose only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from app.schemas.radar import (
    RadarAllegationStatus,
    RadarEventRecord,
    RadarEventType,
    RadarExplanationRecord,
    RadarInformationBasis,
    RadarPublicationStatus,
    RadarSourceVerificationStatus,
    RadarUserStateRecord,
)
from app.schemas.radar_api import (
    RadarActionLevel,
    RadarActionResponse,
    RadarClauseResponse,
    RadarEventDetailResponse,
    RadarFeedCardResponse,
    RadarFeedPageResponse,
    RadarFeedPolicyResponse,
    RadarMatchedPolicyResponse,
    RadarOverviewResponse,
    RadarRelevanceResponse,
    RadarSourceResponse,
    RadarUserStateResponse,
    RadarVerificationResponse,
)
from app.services.radar_matching import RadarMatchingResult

_NO_EXPLANATION = "AI 关联解释尚未生成；请以所列合同原文和匹配原因作为参考。"
_NO_MATCH_GUIDANCE = "如需判断自身保障，请核对保单合同原文或咨询保险公司。"
_MATCH_GUIDANCE = "请核对所列合同条款；是否赔付应以具体合同和实际情况为准。"
_LIMITATION = "合同条款关联不代表理赔结论、违法认定或风险概率。"


def map_overview(
    *,
    radar_status: str,
    monitored_policy_count: int,
    new_related_count: int,
    last_scanned_at: datetime | None,
) -> RadarOverviewResponse:
    """Represent scan state without inferring safety from an empty result set."""

    if radar_status == "never_scanned":
        last_scanned_at = None
    return RadarOverviewResponse(
        radar_status=radar_status,
        monitored_policy_count=monitored_policy_count,
        new_related_count=new_related_count,
        last_scanned_at=last_scanned_at,
    )


def map_user_state(
    state: RadarUserStateRecord | None,
    *,
    event_id: str,
) -> RadarUserStateResponse:
    if state is not None and state.event_id != event_id:
        raise ValueError("Radar user state does not belong to this event")
    return RadarUserStateResponse(
        event_id=event_id,
        is_read=state.is_read if state is not None else False,
        is_saved=state.is_saved if state is not None else False,
        updated_at=state.updated_at if state is not None else None,
    )


def _summary(event: RadarEventRecord) -> str:
    if event.structured_analysis is not None:
        return event.structured_analysis.summary
    return event.summary or event.title


def _assert_public_event(event: RadarEventRecord) -> None:
    if event.is_test_data or event.publication_status != RadarPublicationStatus.PUBLISHED:
        raise ValueError("Radar event is not published for the public API")


def _verification(event: RadarEventRecord) -> RadarVerificationResponse:
    # URL existence, publication review and LLM processing confer no source
    # verification. The least verified source determines this aggregate.
    statuses = [source.verification_status for source in event.sources]
    if statuses and all(status == RadarSourceVerificationStatus.CORROBORATED for status in statuses):
        source_status = RadarSourceVerificationStatus.CORROBORATED
    elif statuses and all(status != RadarSourceVerificationStatus.UNVERIFIED for status in statuses):
        source_status = RadarSourceVerificationStatus.SOURCE_VERIFIED
    else:
        source_status = RadarSourceVerificationStatus.UNVERIFIED
    return RadarVerificationResponse(
        source_status=source_status,
        allegation_status=event.allegation_status,
        information_basis=(event.structured_analysis.information_basis if event.structured_analysis else None),
    )


def _current_matches(
    event: RadarEventRecord,
    matches: Sequence[RadarMatchingResult],
) -> list[RadarMatchingResult]:
    result: dict[str, RadarMatchingResult] = {}
    for match in matches:
        if match.event_id != event.event_id:
            raise ValueError("Radar match does not belong to this event")
        if match.match_status != "matched" or not match.match_id or not match.evidences:
            continue
        if any(
            evidence.match_id != match.match_id
            or (evidence.event_id is not None and evidence.event_id != event.event_id)
            or (evidence.policy_id is not None and evidence.policy_id != match.policy_id)
            or (evidence.user_id is not None and evidence.user_id != match.user_id)
            for evidence in match.evidences
        ):
            raise ValueError("Radar evidence does not belong to this match")
        if match.policy_id in result:
            raise ValueError("Duplicate Radar policy match")
        result[match.policy_id] = match
    return [result[policy_id] for policy_id in sorted(result)]


def _usable_explanation(
    match: RadarMatchingResult,
    explanation: RadarExplanationRecord | None,
) -> RadarExplanationRecord | None:
    if explanation is None:
        return None
    if (
        explanation.event_id != match.event_id
        or explanation.user_id != match.user_id
        or explanation.policy_id != match.policy_id
        or explanation.match_id != match.match_id
        or explanation.match_version != match.match_version
        or explanation.match_status != "matched"
        or explanation.relevance_level != match.relevance_level
    ):
        return None
    evidence_by_id = {evidence.evidence_id: evidence for evidence in match.evidences}
    if len(evidence_by_id) != len(match.evidences):
        return None
    if not set(explanation.association_evidence_ids) <= evidence_by_id.keys():
        return None
    for clause in explanation.similar_clauses:
        evidence = evidence_by_id.get(clause.evidence_id)
        if evidence is None or (
            clause.chunk_id != evidence.chunk_id
            or clause.page_start != evidence.page_start
            or clause.page_end != evidence.page_end
            or clause.section_title != evidence.section_title
            or clause.excerpt != evidence.excerpt
        ):
            return None
    return explanation


def _policy(
    match: RadarMatchingResult,
    explanation: RadarExplanationRecord | None,
) -> RadarMatchedPolicyResponse:
    explanation = _usable_explanation(match, explanation)
    reasons = (
        {clause.evidence_id: clause.relevance_reason for clause in explanation.similar_clauses}
        if explanation is not None
        else {}
    )
    return RadarMatchedPolicyResponse(
        policy_id=match.policy_id,
        match_status="matched",
        relevance_level=match.relevance_level,
        matched_topics=list(match.matched_topics),
        explanation_status="available" if explanation is not None else "pending",
        explanation=explanation.association_reason if explanation is not None else (match.match_reason or _NO_EXPLANATION),
        limitations=list(explanation.limitations) if explanation is not None else [_LIMITATION],
        clauses=[
            RadarClauseResponse(
                evidence_id=evidence.evidence_id,
                chunk_id=evidence.chunk_id,
                page_start=evidence.page_start,
                page_end=evidence.page_end,
                section_title=evidence.section_title,
                excerpt=evidence.excerpt,
                match_reason=evidence.match_reason,
                relevance_reason=reasons.get(evidence.evidence_id),
            )
            for evidence in match.evidences
        ],
    )


def _relevance(policies: Sequence[RadarMatchedPolicyResponse]) -> RadarRelevanceResponse:
    if not policies:
        return RadarRelevanceResponse(
            match_status=None,
            level=None,
            explanation=None,
            explanation_status="not_applicable",
            explanation_policy_id=None,
            matched_topics=[],
            limitations=[],
        )
    first = next((policy for policy in policies if policy.explanation_status == "available"), policies[0])
    levels = {policy.relevance_level for policy in policies}
    topics = list(dict.fromkeys(topic for policy in policies for topic in policy.matched_topics))
    limitations = list(dict.fromkeys(text for policy in policies for text in policy.limitations))
    return RadarRelevanceResponse(
        match_status="matched",
        level=first.relevance_level if len(levels) == 1 else None,
        explanation=first.explanation,
        explanation_status=first.explanation_status,
        explanation_policy_id=first.policy_id,
        matched_topics=topics,
        limitations=limitations[:8],
    )


def _action_level(
    event: RadarEventRecord,
    verification: RadarVerificationResponse,
    policies: Sequence[RadarMatchedPolicyResponse],
) -> RadarActionLevel:
    # R3's low level is always informational. Escalation requires stronger
    # R3 evidence and a formal finding; source verification alone proves no
    # complaint or claim dispute. R4 prose is never an escalation input.
    if not policies or any(policy.relevance_level in (None, "low") for policy in policies):
        return RadarActionLevel.INFO
    if event.event_type in {RadarEventType.CONSUMER_COMPLAINT, RadarEventType.CLAIM_DISPUTE}:
        return RadarActionLevel.INFO
    formal = (
        (event.event_type == RadarEventType.REGULATION and verification.information_basis == RadarInformationBasis.REGULATORY_FINDING)
        or (event.event_type == RadarEventType.COURT_CASE and verification.information_basis == RadarInformationBasis.JUDICIAL_FINDING)
    )
    if not formal or verification.source_status == RadarSourceVerificationStatus.UNVERIFIED:
        return RadarActionLevel.INFO
    if (
        all(policy.relevance_level == "high" for policy in policies)
        and verification.source_status == RadarSourceVerificationStatus.CORROBORATED
        and verification.allegation_status == RadarAllegationStatus.CONFIRMED
    ):
        return RadarActionLevel.CHECK
    return RadarActionLevel.ATTENTION


def _action(
    event: RadarEventRecord,
    verification: RadarVerificationResponse,
    policies: Sequence[RadarMatchedPolicyResponse],
    explanations: Mapping[str, RadarExplanationRecord],
) -> RadarActionResponse:
    guidance = list(dict.fromkeys(
        suggestion
        for policy in policies
        for suggestion in (
            explanations[policy.policy_id].action_suggestions
            if policy.explanation_status == "available" and policy.policy_id in explanations
            else []
        )
    ))
    if not guidance:
        guidance = [_MATCH_GUIDANCE if policies else _NO_MATCH_GUIDANCE]
    return RadarActionResponse(
        level=_action_level(event, verification, policies),
        guidance=guidance[:8],
    )


def _mapped_parts(
    event: RadarEventRecord,
    matches: Sequence[RadarMatchingResult],
    explanations: Mapping[str, RadarExplanationRecord] | None,
) -> tuple[list[RadarMatchedPolicyResponse], RadarVerificationResponse, RadarRelevanceResponse, RadarActionResponse]:
    explanations = explanations or {}
    policies = [_policy(match, explanations.get(match.policy_id)) for match in _current_matches(event, matches)]
    verification = _verification(event)
    return policies, verification, _relevance(policies), _action(event, verification, policies, explanations)


def map_feed_card(
    event: RadarEventRecord,
    *,
    matches: Sequence[RadarMatchingResult] = (),
    explanations: Mapping[str, RadarExplanationRecord] | None = None,
    user_state: RadarUserStateRecord | None = None,
) -> RadarFeedCardResponse:
    _assert_public_event(event)
    policies, verification, relevance, action = _mapped_parts(event, matches, explanations)
    return RadarFeedCardResponse(
        id=event.event_id,
        title=event.title,
        summary=_summary(event),
        event_type=event.event_type,
        published_at=event.published_at,
        relevance=relevance,
        verification=verification,
        matched_policies=[
            RadarFeedPolicyResponse(
                policy_id=policy.policy_id,
                relevance_level=policy.relevance_level,
                matched_topics=list(policy.matched_topics),
                clauses=list(policy.clauses),
            )
            for policy in policies
        ],
        action=action,
        user_state=map_user_state(user_state, event_id=event.event_id),
    )


def map_feed_page(
    *,
    tab: str,
    items: Sequence[RadarFeedCardResponse],
    next_cursor: str | None,
) -> RadarFeedPageResponse:
    return RadarFeedPageResponse(tab=tab, items=list(items), next_cursor=next_cursor)


def map_event_detail(
    event: RadarEventRecord,
    *,
    matches: Sequence[RadarMatchingResult] = (),
    explanations: Mapping[str, RadarExplanationRecord] | None = None,
    user_state: RadarUserStateRecord | None = None,
) -> RadarEventDetailResponse:
    _assert_public_event(event)
    policies, verification, relevance, action = _mapped_parts(event, matches, explanations)
    return RadarEventDetailResponse(
        id=event.event_id,
        title=event.title,
        summary=_summary(event),
        event_type=event.event_type,
        published_at=event.published_at,
        relevance=relevance,
        matched_policies=policies,
        sources=[
            RadarSourceResponse(
                source_id=source.source_id,
                name=source.name,
                url=source.url,
                source_type=source.source_type,
                verification_status=source.verification_status,
                published_at=source.published_at,
                is_primary=source.is_primary,
            )
            for source in event.sources
        ],
        verification=verification,
        action=action,
        user_state=map_user_state(user_state, event_id=event.event_id),
    )


__all__ = [
    "map_overview",
    "map_user_state",
    "map_feed_card",
    "map_feed_page",
    "map_event_detail",
]
