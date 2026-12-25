"""Read-only Radar presentation service for the authenticated R5 API.

GET endpoints use persisted R2/R3/R4 records only. In particular they never
start a match, retrieve from Milvus, or ask DeepSeek for an explanation.
"""

from __future__ import annotations

import base64
import json
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Any, Callable, Literal

from app.schemas.radar import RadarEventRecord, RadarEventType, RadarMatchStatus
from app.schemas.radar_api import (
    RadarEventDetailResponse,
    RadarFeedPageResponse,
    RadarOverviewResponse,
    RadarUserStateResponse,
    RadarPolicyResponse,
    RadarPolicyListResponse,
    RadarPolicyDetailResponse,
)
from app.services.policy_storage import PolicyStorage
from app.config import settings
from app.schemas.policy import InsuredPersonInfo
from app.schemas.summary import SUMMARY_SCHEMA_VERSION, InsuranceType, PolicySummaryResponse, SummaryFact, SummaryFactStatus, validate_fact
from app.services.summary_pipeline import SummaryCacheStore
from pydantic import BaseModel, ValidationError
from app.services.radar_api_mapper import (
    map_event_detail,
    map_feed_card,
    map_feed_page,
    map_overview,
    map_user_state,
)
from app.services.radar_explanation import RadarExplanationService
from app.services.radar_matching import RadarMatchingResult, RadarMatchingService
from app.services.radar_discovery_matching import DiscoveryPolicyMatcher, source_key
from app.services.radar_web import UpstreamError
from app.services.radar_store import RadarAccessError, RadarStore


class RadarCursorError(ValueError):
    """An opaque feed cursor is malformed or belongs to another feed filter."""


class RadarAPIService:
    """Presentation boundary for R5, with a future entitlement check seam.

    The caller supplies an identity from the existing Bearer dependency. Every
    personalized policy result is then rechecked through R3, which validates
    current AuthStore ownership, the original file, and the ready state.
    """

    MAX_PAGE_SIZE = 50

    def __init__(
        self,
        store: RadarStore,
        matching_service: RadarMatchingService,
        explanation_service: RadarExplanationService,
        *,
        policy_storage: PolicyStorage | None = None,
        status_reader: Callable[[str], dict[str, Any]] | None = None,
        summary_cache: SummaryCacheStore | None = None,
        parsed_dir: Path | None = None,
        summary_access: Callable[[str, str], bool] | None = None,
    ) -> None:
        if (
            matching_service.store.path != store.path
            or explanation_service.store.path != store.path
        ):
            raise ValueError("Radar API services must share one RadarStore database")
        self.store = store
        self.matching_service = matching_service
        self.explanation_service = explanation_service
        self.policy_storage = policy_storage or matching_service.policy_storage
        self.status_reader = status_reader or matching_service.status_reader
        self.summary_cache = summary_cache or SummaryCacheStore()
        self.parsed_dir = Path(parsed_dir) if parsed_dir is not None else Path(settings.parsed_dir)
        self.summary_access = summary_access or (lambda _user, _policy: not settings.analysis_payment_required)
        self.discovery_matcher = DiscoveryPolicyMatcher(store.path, store.auth_store,
            policy_storage=self.policy_storage, chunker=matching_service.chunker, status_reader=self.status_reader)

    @staticmethod
    def _encode_cursor(
        event: RadarEventRecord, *, tab: str, event_type: RadarEventType | None
    ) -> str:
        value = {
            "v": 1,
            "tab": tab,
            "event_type": event_type.value if event_type is not None else None,
            "published_at": event.published_at.isoformat(),
            "event_id": event.event_id,
        }
        raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _decode_cursor(
        cursor: str | None, *, tab: str, event_type: RadarEventType | None
    ) -> tuple[str, str] | None:
        if cursor is None:
            return None
        if not cursor or len(cursor) > 512:
            raise RadarCursorError("无效的分页游标")
        try:
            raw = base64.b64decode(
                cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
            )
            value = json.loads(raw)
            if not isinstance(value, dict) or set(value) != {
                "v", "tab", "event_type", "published_at", "event_id"
            }:
                raise ValueError("wrong cursor shape")
            stamp = value["published_at"]
            event_id = value["event_id"]
            parsed = datetime.fromisoformat(stamp)
            if (
                value["v"] != 1
                or value["tab"] != tab
                or value["event_type"] != (event_type.value if event_type else None)
                or parsed.tzinfo is None
                or parsed.utcoffset() is None
                or not isinstance(event_id, str)
                or not event_id
                or len(event_id) > 128
            ):
                raise ValueError("cursor does not match this feed")
            return stamp, event_id
        except (TypeError, ValueError, UnicodeDecodeError):
            raise RadarCursorError("无效的分页游标") from None

    def _current_matched_policies(
        self, user_id: str, event_id: str | None = None
    ) -> dict[str, list[RadarMatchingResult]]:
        """Exclude R1 legacy, stale, deleted, unready and cross-user matches."""
        grouped: dict[str, list[RadarMatchingResult]] = {}
        rows = self.store.list_user_matches(user_id, event_id=event_id)
        for row in rows:
            if row.match_status != RadarMatchStatus.MATCHED:
                continue
            try:
                match = self.matching_service.get_current_match(
                    row.event_id, user_id, row.policy_id
                )
            except RadarAccessError:
                continue
            if match is None or match.match_status != "matched" or not match.evidences:
                continue
            grouped.setdefault(row.event_id, []).append(match)
        for matches in grouped.values():
            matches.sort(key=lambda item: item.policy_id)
        return grouped

    def _current_explanations(
        self, event_id: str, user_id: str, matches: list[RadarMatchingResult]
    ) -> dict[str, Any]:
        explanations: dict[str, Any] = {}
        for match in matches:
            try:
                explanation = self.explanation_service.get_current_explanation(
                    event_id, user_id, match.policy_id
                )
            except RadarAccessError:
                continue
            if explanation is not None:
                explanations[match.policy_id] = explanation
        return explanations

    def _monitored_policy_count(self, user_id: str) -> int:
        count = 0
        for policy_id in self.store.auth_store.owned_policy_ids(user_id):
            if (
                self.policy_storage.exists(policy_id)
                and self.status_reader(policy_id).get("status") == "ready"
            ):
                count += 1
        return count

    def overview(self, user_id: str) -> RadarOverviewResponse:
        scan = self.store.get_scan_state(user_id)
        related = self._current_matched_policies(user_id)
        unread_count = 0
        for event_id in related:
            if self.store.get_published_event(event_id) is None:
                continue
            state = self.store.get_published_user_state(user_id, event_id)
            if state is None or not state.is_read:
                unread_count += 1
        return map_overview(
            radar_status=scan["status"],
            monitored_policy_count=self._monitored_policy_count(user_id),
            new_related_count=unread_count,
            last_scanned_at=scan["last_completed_at"],
        )

    def feed(
        self,
        user_id: str,
        *,
        tab: Literal["mine", "industry"],
        limit: int = 20,
        cursor: str | None = None,
        event_type: RadarEventType | None = None,
    ) -> RadarFeedPageResponse:
        if not 1 <= limit <= self.MAX_PAGE_SIZE:
            raise ValueError("limit must be between 1 and 50")
        before = self._decode_cursor(cursor, tab=tab, event_type=event_type)
        if tab == "industry":
            events = self.store.list_published_events(
                event_type=event_type, before=before, limit=limit + 1
            )
            selected = events[:limit]
            cards = [
                map_feed_card(
                    event,
                    user_state=self.store.get_published_user_state(user_id, event.event_id),
                )
                for event in selected
            ]
            has_more = len(events) > limit
        else:
            grouped = self._current_matched_policies(user_id)
            events = []
            for event_id in grouped:
                event = self.store.get_published_event(event_id)
                if event is None or (event_type is not None and event.event_type != event_type):
                    continue
                key = (event.published_at.isoformat(), event.event_id)
                if before is None or key < before:
                    events.append(event)
            events.sort(key=lambda event: (event.published_at, event.event_id), reverse=True)
            selected = events[:limit]
            cards = [
                map_feed_card(
                    event,
                    matches=grouped[event.event_id],
                    explanations=self._current_explanations(
                        event.event_id, user_id, grouped[event.event_id]
                    ),
                    user_state=self.store.get_published_user_state(user_id, event.event_id),
                )
                for event in selected
            ]
            has_more = len(events) > limit
        next_cursor = (
            self._encode_cursor(selected[-1], tab=tab, event_type=event_type)
            if has_more and selected else None
        )
        return map_feed_page(tab=tab, items=cards, next_cursor=next_cursor)

    @staticmethod
    def _summary_facts_valid(value) -> bool:
        if isinstance(value, SummaryFact):
            return not validate_fact(value)
        if isinstance(value, BaseModel):
            return all(RadarAPIService._summary_facts_valid(item) for item in value.__dict__.values())
        if isinstance(value, list):
            return all(RadarAPIService._summary_facts_valid(item) for item in value)
        return True

    def _cached_policy_summary(self, user_id: str, policy_id: str, status: str):
        if status != "ready":
            return ("unavailable" if status == "failed" else "pending"), None
        if not self.summary_access(user_id, policy_id):
            return "unavailable", None
        entry = self.summary_cache.read(policy_id)
        if entry is None:
            return ("unavailable" if self.summary_cache.path(policy_id).exists() else "not_generated"), None
        if (entry.schema_version != SUMMARY_SCHEMA_VERSION or entry.summary.policy_id != policy_id
                or not entry.source_fingerprint or not self._summary_facts_valid(entry.summary)):
            return "unavailable", None
        # Same source fingerprint as SummaryPipeline, without constructing a
        # generator, retrieval pipeline, OCR engine, or reading the original PDF.
        digest = hashlib.sha256()
        try:
            for name in ("parsed.json", "chunks.json"):
                source = self.parsed_dir / policy_id / name
                digest.update(name.encode())
                digest.update(source.read_bytes() if source.exists() else b"missing")
        except OSError:
            return "unavailable", None
        if digest.hexdigest() != entry.source_fingerprint:
            return "unavailable", None
        return "available", PolicySummaryResponse.from_result(entry.summary, entry.schema_version, entry.generated_at)

    def _published_policy_matches(self, user_id: str):
        # Iterate all current matches rather than the first feed page. Public
        # discovery results without a reviewed contract association never enter.
        grouped = self._current_matched_policies(user_id)
        result = {}
        for event_id, matches in grouped.items():
            event = self.store.get_published_event(event_id)
            if event is not None:
                result[event_id] = (event, matches)
        return result

    def _policy_card(self, user_id: str, item: dict, published):
        policy_id = item["policy_id"]
        try:
            state = self.status_reader(policy_id)
            if not isinstance(state, dict):
                raise ValueError("invalid saved state")
        except (OSError, ValueError, RuntimeError):
            state = {"status": "failed", "error": True}
        status = state.get("status")
        if status not in {"uploaded", "processing", "failed", "ready"}:
            status = "uploaded"
        stage = state.get("stage")
        if stage not in {"parse", "chunk", "index", "ready", "payment"}:
            stage = None
        try:
            person = InsuredPersonInfo.model_validate(item["insured_person"]) if item.get("insured_person") else None
        except (ValueError, ValidationError):
            person = None
        summary_status, summary = self._cached_policy_summary(user_id, policy_id, status)
        related, topics = set(), set()
        for event_id, (_, matches) in published.items():
            for match in matches:
                if match.policy_id == policy_id:
                    related.add(event_id)
                    topics.update(match.matched_topics)
        discovery_check, discovery_events = self._private_policy_view(user_id, policy_id, published)
        for event in discovery_events:
            topics.update(event['matched_topics'])
        def fact_value(fact):
            return fact.value.strip() if fact.status == SummaryFactStatus.FOUND and fact.value else None
        product_name = fact_value(summary.basic_info.product_name) if summary else None
        insurer = fact_value(summary.basic_info.insurer) if summary else None
        insurance_type = fact_value(summary.basic_info.insurance_type) if summary else None
        if insurance_type not in {kind.value for kind in InsuranceType}:
            insurance_type = None
        card = RadarPolicyResponse(
            policy_id=policy_id, original_filename=item["original_filename"], uploaded_at=item["uploaded_at"],
            insured_person=person, status=status, stage=stage,
            error="保单处理失败，请重试" if state.get("error") else None,
            summary_status=summary_status, product_name=product_name, insurer=insurer,
            insurance_type=insurance_type,
            major_coverages=[{"title":coverage.title,"summary":coverage.summary} for coverage in summary.major_coverages] if summary else [],
            related_event_count=len(related)+len(discovery_events), matched_topics=sorted(topics),
            discovery_check=discovery_check,
        )
        return card, summary

    def _private_policy_view(self, user_id, policy_id, published):
        check, events = self.discovery_matcher.policy_view(user_id, policy_id)
        public_sources = set()
        for event, matches in published.values():
            if any(match.policy_id == policy_id for match in matches):
                for source in event.sources:
                    try: public_sources.add(source_key(str(source.url)))
                    except (ValueError, UpstreamError): pass
        return check, [event for event in events if source_key(event['url']) not in public_sources]

    def policy_list(self, user_id: str) -> RadarPolicyListResponse:
        owned = self.store.auth_store.owned_policy_ids(user_id)
        published = self._published_policy_matches(user_id)
        cards = []
        for item in self.policy_storage.list_policies():
            policy_id = item["policy_id"]
            if policy_id not in owned or not self.store.auth_store.owns_policy(policy_id, user_id):
                continue
            card, _ = self._policy_card(user_id, item, published)
            cards.append(card)
        return RadarPolicyListResponse(policies=cards)

    def policy_detail(self, policy_id: str, user_id: str, *, event_type: RadarEventType | None = None):
        if (not self.store.auth_store.owns_policy(policy_id, user_id)
                or not self.policy_storage.exists(policy_id)):
            return None
        item = next((item for item in self.policy_storage.list_policies() if item["policy_id"] == policy_id), None)
        if item is None:
            return None
        published = self._published_policy_matches(user_id)
        card, summary = self._policy_card(user_id, item, published)
        events = []
        for event, matches in sorted(published.values(), key=lambda pair: (pair[0].published_at,pair[0].event_id), reverse=True):
            scoped = [match for match in matches if match.policy_id == policy_id]
            if not scoped or (event_type is not None and event.event_type != event_type):
                continue
            events.append(map_event_detail(event, matches=scoped,
                explanations=self._current_explanations(event.event_id, user_id, scoped),
                user_state=self.store.get_published_user_state(user_id, event.event_id)))
        # A concurrent delete/unbind cannot turn into a stale cross-owner read.
        if not self.store.auth_store.owns_policy(policy_id, user_id) or not self.policy_storage.exists(policy_id):
            return None
        _, private_events = self._private_policy_view(user_id, policy_id, published)
        if event_type is not None:
            private_events = [event for event in private_events if event['event_type'] == event_type.value]
        return RadarPolicyDetailResponse(policy=card, summary=summary, events=events, discovery_events=private_events)

    def event_detail(self, event_id: str, user_id: str) -> RadarEventDetailResponse | None:
        event = self.store.get_published_event(event_id)
        if event is None:
            return None
        matches = self._current_matched_policies(user_id, event_id=event_id).get(event_id, [])
        return map_event_detail(
            event,
            matches=matches,
            explanations=self._current_explanations(event_id, user_id, matches),
            user_state=self.store.get_published_user_state(user_id, event_id),
        )

    def update_user_state(
        self, event_id: str, user_id: str, *, is_read: bool | None, is_saved: bool | None
    ) -> RadarUserStateResponse:
        state = self.store.set_published_user_state(
            user_id, event_id, is_read=is_read, is_saved=is_saved
        )
        return map_user_state(state, event_id=event_id)

