"""Bounded R6 Radar scans over current user-owned, ready policies.

One event-policy pair is one independent work item. R2, R3 and R4 retain
their own transactional claims and version checks. A scan only describes the
work it planned and completed; it never publishes an event or changes source
verification. Default execution makes no paid model request.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from app.config import settings
from app.llm.radar_deepseek import DeepSeekRadarGenerator
from app.llm.radar_explanation_deepseek import RadarDeepSeekExplanationGenerator
from app.schemas.radar import RadarEventRecord, RadarScanRunStats
from app.services.policy_storage import PolicyStorage
from app.services.radar_explanation import RadarExplanationService
from app.services.radar_matching import RadarMatchingResult, RadarMatchingService
from app.services.radar_processor import RadarProcessor
from app.services.radar_store import RadarAccessError, RadarStore
from app.services.retrieval_pipeline import RetrievalPipeline


class RadarScanSafetyError(ValueError):
    """A scan would cross the test, publication, or paid-call boundary."""


@dataclass(frozen=True)
class RadarScanItem:
    event_id: str
    policy_id: str
    match_status: Literal["matched", "not_matched", "insufficient_evidence", "failed"]
    explanation_status: Literal["available", "pending", "fallback", "not_applicable"]
    error_code: str | None = None


@dataclass(frozen=True)
class RadarScanResult:
    scan_id: str | None
    status: Literal["dry_run", "completed", "partial_failed", "failed"]
    planned_event_count: int
    planned_policy_count: int
    scanned_event_count: int
    scanned_policy_count: int
    matched_count: int
    not_matched_count: int
    insufficient_evidence_count: int
    failed_count: int
    explanation_fallback_count: int
    explanation_pending_count: int
    llm_request_count: int
    token_usage_status: Literal["available", "unavailable"]
    llm_prompt_tokens: int | None
    llm_completion_tokens: int | None
    llm_total_tokens: int | None
    duration_ms: int
    event_ids: list[str] = field(default_factory=list)
    policy_ids: list[str] = field(default_factory=list)
    items: list[RadarScanItem] = field(default_factory=list)


_OPERATIONAL_RETRIEVAL_ERRORS = {
    "missing_chunk_manifest",
    "invalid_chunk_manifest",
    "invalid_retrieval_policy",
    "retrieval_error",
}


class RadarScanService:
    """R6 controlled worker entrypoint; no scheduler or public write API."""

    MAX_EVENTS = 50
    MAX_REAL_LLM_REQUESTS = 10

    def __init__(
        self,
        store: RadarStore,
        matching_service: RadarMatchingService,
        explanation_service: RadarExplanationService,
        *,
        processor: RadarProcessor | None = None,
        policy_storage: PolicyStorage | None = None,
        status_reader: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        if (
            matching_service.store.path != store.path
            or explanation_service.store.path != store.path
            or (processor is not None and processor.store.path != store.path)
        ):
            raise ValueError("All Radar scan stages must share one RadarStore database")
        self.store = store
        self.matching_service = matching_service
        self.explanation_service = explanation_service
        self.processor = processor
        self.policy_storage = policy_storage or matching_service.policy_storage
        self.status_reader = status_reader or matching_service.status_reader
        self._real_processor: RadarProcessor | None = None
        self._real_explainer: RadarExplanationService | None = None

    def _select_events(
        self, event_ids: list[str] | None, max_events: int, include_test_data: bool
    ) -> list[RadarEventRecord]:
        if include_test_data:
            if (
                self.store.environment != "development"
                or self.store.path.resolve() == (settings.data_dir / "auth.sqlite3").resolve()
            ):
                raise RadarScanSafetyError("Mock scans require an isolated development database")
        if event_ids is not None:
            if not event_ids or len(event_ids) > max_events or len(event_ids) != len(set(event_ids)):
                raise ValueError("event_ids must be unique and within max_events")
            events: list[RadarEventRecord] = []
            for event_id in event_ids:
                event = (
                    self.store.get_event(event_id, include_test_data=True)
                    if include_test_data else self.store.get_published_event(event_id)
                )
                if event is None or event.is_test_data != include_test_data:
                    raise RadarScanSafetyError("Event is outside this scan's publication boundary")
                events.append(event)
            return events
        if not include_test_data:
            return self.store.list_published_events(limit=max_events)
        # R1 list_events intentionally includes real rows when Mock access is
        # enabled. Filter explicitly, with a finite read cap, to avoid mixing.
        events = []
        for offset in range(0, 1000, 100):
            page = self.store.list_events(include_test_data=True, limit=100, offset=offset)
            events.extend(event for event in page if event.is_test_data)
            if len(events) >= max_events or len(page) < 100:
                return events[:max_events]
        raise RadarScanSafetyError("Specify event IDs when the test database has over 1000 events")

    def _ready_policies(self, user_id: str) -> tuple[list[str], list[str]]:
        ready: list[str] = []
        unreadable: list[str] = []
        for policy_id in sorted(self.store.auth_store.owned_policy_ids(user_id)):
            try:
                if not self.policy_storage.exists(policy_id):
                    continue
                status = self.status_reader(policy_id)
                if not isinstance(status, dict):
                    raise ValueError("Invalid policy status")
                if status.get("status") == "ready":
                    ready.append(policy_id)
            except Exception:
                # Readiness is unknown. Record this policy as a failed
                # preflight work item without calling retrieval for it.
                unreadable.append(policy_id)
        return ready, unreadable

    def _real_processor_or_none(self, allow_real_llm: bool) -> RadarProcessor | None:
        if self.processor is not None:
            if isinstance(self.processor.generator, DeepSeekRadarGenerator) and not allow_real_llm:
                return None
            return self.processor
        if not allow_real_llm:
            return None
        if self._real_processor is None:
            self._real_processor = RadarProcessor(
                self.store, DeepSeekRadarGenerator(max_retries=0)
            )
        return self._real_processor

    def _explainer_or_none(self, allow_real_llm: bool) -> RadarExplanationService | None:
        generator = self.explanation_service._generator
        if generator is not None:
            if isinstance(generator, RadarDeepSeekExplanationGenerator) and not allow_real_llm:
                return None
            return self.explanation_service
        if not allow_real_llm:
            return None
        if self._real_explainer is None:
            self._real_explainer = RadarExplanationService(
                self.store,
                self.matching_service,
                generator=RadarDeepSeekExplanationGenerator(max_retries=0),
            )
        return self._real_explainer

    def _check_retrieval(
        self, allow_real_retrieval: bool, allow_cloud_retrieval: bool
    ) -> None:
        pipeline = self.matching_service._retrieval_pipeline
        real = pipeline is None or isinstance(pipeline, RetrievalPipeline)
        if real and not (
            allow_real_retrieval and os.getenv("RADAR_ENABLE_REAL_RETRIEVAL_SMOKE") == "1"
        ):
            raise RadarScanSafetyError("Real retrieval requires an explicit smoke-test gate")
        if pipeline is None:
            cloud = settings.reranker_provider == "siliconflow"
        elif isinstance(pipeline, RetrievalPipeline):
            cloud = str(getattr(pipeline.reranker, "name", "")).startswith("siliconflow:")
        else:
            cloud = False  # Injected Fake Retrieval never calls a provider.
        if cloud and not (
            allow_cloud_retrieval and os.getenv("RADAR_ENABLE_CLOUD_RETRIEVAL_SMOKE") == "1"
        ):
            raise RadarScanSafetyError("Cloud retrieval requires an explicit smoke-test gate")

    @staticmethod
    def _generator_snapshot(generator: Any) -> tuple[int, int, int, int, int]:
        return (
            int(getattr(generator, "llm_call_count", 0)),
            int(getattr(generator, "total_prompt_tokens", 0)),
            int(getattr(generator, "total_completion_tokens", 0)),
            int(getattr(generator, "usage_observation_count", 0)),
            int(getattr(generator, "usage_missing_count", 0)),
        )

    def execute(
        self,
        user_id: str,
        *,
        event_ids: list[str] | None = None,
        max_events: int = 10,
        include_test_data: bool = False,
        dry_run: bool = False,
        allow_real_llm: bool = False,
        max_llm_requests: int = 0,
        allow_real_retrieval: bool = False,
        allow_cloud_retrieval: bool = False,
    ) -> RadarScanResult:
        if type(max_events) is not int or not 1 <= max_events <= self.MAX_EVENTS:
            raise ValueError("max_events must be between 1 and 50")
        if type(max_llm_requests) is not int or not 0 <= max_llm_requests <= self.MAX_REAL_LLM_REQUESTS:
            raise ValueError("max_llm_requests must be between 0 and 10")
        if allow_real_llm and (
            os.getenv("RADAR_ENABLE_REAL_LLM_SMOKE") != "1" or max_llm_requests == 0
        ):
            raise RadarScanSafetyError("Real DeepSeek requires an explicit smoke-test gate and budget")
        if not allow_real_llm and max_llm_requests:
            raise RadarScanSafetyError("A real LLM budget requires allow_real_llm")
        started = time.monotonic()
        events = self._select_events(event_ids, max_events, include_test_data)
        ready_policies, unreadable_policies = self._ready_policies(user_id)
        policies = sorted(ready_policies + unreadable_policies)
        unreadable_policy_ids = set(unreadable_policies)
        if dry_run:
            return RadarScanResult(
                scan_id=None, status="dry_run",
                planned_event_count=len(events), planned_policy_count=len(policies),
                scanned_event_count=0, scanned_policy_count=0,
                matched_count=0, not_matched_count=0,
                insufficient_evidence_count=0, failed_count=0,
                explanation_fallback_count=0, explanation_pending_count=0,
                llm_request_count=0, token_usage_status="unavailable",
                llm_prompt_tokens=None, llm_completion_tokens=None, llm_total_tokens=None,
                duration_ms=int((time.monotonic() - started) * 1000),
                event_ids=[event.event_id for event in events], policy_ids=policies,
            )
        if events and ready_policies:
            self._check_retrieval(allow_real_retrieval, allow_cloud_retrieval)
        run = self.store.create_scan_run(
            user_id, planned_event_count=len(events), planned_policy_count=len(policies),
            planned_task_count=len(events) * len(policies),
        )
        items: list[RadarScanItem] = []
        matched = not_matched = insufficient = failures = fallbacks = pending = 0
        failed_policies: set[str] = set()
        real_calls = prompt_tokens = completion_tokens = observed_usage = missing_usage = 0
        visited_events = 0

        def capture_call(generator: Any, operation: Callable[[], Any]) -> Any:
            nonlocal real_calls, prompt_tokens, completion_tokens, observed_usage, missing_usage
            real = isinstance(generator, (DeepSeekRadarGenerator, RadarDeepSeekExplanationGenerator))
            if not real:
                return operation()
            possible = int(getattr(generator, "_max_retries", 0)) + 1
            if real_calls + possible > max_llm_requests:
                raise RadarScanSafetyError("Real LLM request budget exhausted")
            before = self._generator_snapshot(generator)
            try:
                return operation()
            finally:
                after = self._generator_snapshot(generator)
                real_calls += max(0, after[0] - before[0])
                prompt_tokens += max(0, after[1] - before[1])
                completion_tokens += max(0, after[2] - before[2])
                observed_usage += max(0, after[3] - before[3])
                missing_usage += max(0, after[4] - before[4])

        def fail_pair(event_id: str, policy_id: str, code: str) -> None:
            nonlocal failures
            failures += 1
            failed_policies.add(policy_id)
            items.append(RadarScanItem(event_id, policy_id, "failed", "not_applicable", code))

        try:
            for selected in events:
                visited_events += 1
                event_id = selected.event_id
                if not policies:
                    continue
                current = self.store.get_event(event_id, include_test_data=include_test_data)
                if current is None or current.is_test_data != include_test_data:
                    for policy_id in policies:
                        fail_pair(event_id, policy_id, "event_unavailable")
                    continue
                if include_test_data:
                    processor = self._real_processor_or_none(allow_real_llm)
                    if processor is not None:
                        try:
                            processed = capture_call(
                                processor.generator,
                                lambda: processor.process_event(event_id, include_test_data=True),
                            )
                        except RadarScanSafetyError:
                            processed = None
                        except Exception:
                            processed = None
                        if processed is None or processed.status == "failed":
                            for policy_id in policies:
                                fail_pair(event_id, policy_id, "analysis_failed")
                            continue
                    elif current.processing_status != "completed" or current.structured_analysis is None:
                        for policy_id in policies:
                            fail_pair(event_id, policy_id, "analysis_pending")
                        continue
                elif self.store.get_published_event(event_id) is None:
                    for policy_id in policies:
                        fail_pair(event_id, policy_id, "publication_changed")
                    continue
                for policy_id in policies:
                    if policy_id in unreadable_policy_ids:
                        fail_pair(event_id, policy_id, "policy_readiness_unavailable")
                        continue
                    try:
                        result = self.matching_service.match_event_for_policy(
                            event_id, user_id, policy_id, include_test_data=include_test_data
                        )
                        # R3 rechecks its version in the commit. Check once more
                        # before reporting success, including physical deletion.
                        current_match = self.matching_service.get_current_match(
                            event_id, user_id, policy_id, include_test_data=include_test_data
                        )
                        if (
                            current_match is None
                            or current_match.match_version != result.match_version
                            or (not include_test_data and self.store.get_published_event(event_id) is None)
                        ):
                            fail_pair(event_id, policy_id, "match_stale")
                            continue
                    except RadarAccessError:
                        fail_pair(event_id, policy_id, "policy_or_event_unavailable")
                        continue
                    except Exception:
                        fail_pair(event_id, policy_id, "matching_failed")
                        continue
                    if result.match_status == "not_matched":
                        not_matched += 1
                        items.append(RadarScanItem(event_id, policy_id, "not_matched", "not_applicable"))
                        continue
                    if result.match_status == "insufficient_evidence":
                        code = result.retrieval_metadata.get("error_code")
                        if code in _OPERATIONAL_RETRIEVAL_ERRORS:
                            fail_pair(event_id, policy_id, str(code))
                        else:
                            insufficient += 1
                            items.append(RadarScanItem(
                                event_id, policy_id, "insufficient_evidence", "not_applicable"
                            ))
                        continue
                    if result.match_status != "matched" or not result.evidences:
                        fail_pair(event_id, policy_id, "invalid_match")
                        continue
                    try:
                        prior = self.explanation_service.get_current_explanation(
                            event_id, user_id, policy_id, include_test_data=include_test_data
                        )
                    except RadarAccessError:
                        fail_pair(event_id, policy_id, "policy_or_event_unavailable")
                        continue
                    if prior is not None:
                        matched += 1
                        items.append(RadarScanItem(event_id, policy_id, "matched", "available"))
                        continue
                    explainer = self._explainer_or_none(allow_real_llm)
                    if explainer is None:
                        matched += 1
                        pending += 1
                        items.append(RadarScanItem(event_id, policy_id, "matched", "pending"))
                        continue
                    try:
                        outcome = capture_call(
                            explainer.generator,
                            lambda: explainer.explain_match(
                                event_id, user_id, policy_id, include_test_data=include_test_data
                            ),
                        )
                        # An explanation failure is explicitly recorded by R4.
                        # It does not erase the already committed R3 evidence.
                        if outcome.status == "fallback":
                            matched += 1
                            fallbacks += 1
                            failures += 1
                            failed_policies.add(policy_id)
                            items.append(RadarScanItem(
                                event_id, policy_id, "matched", "fallback",
                                outcome.error_code or "explanation_failed",
                            ))
                            continue
                        refreshed = self.matching_service.get_current_match(
                            event_id, user_id, policy_id, include_test_data=include_test_data
                        )
                        if refreshed is None or refreshed.match_version != result.match_version:
                            fail_pair(event_id, policy_id, "match_stale")
                            continue
                        matched += 1
                        items.append(RadarScanItem(event_id, policy_id, "matched", "available"))
                    except RadarScanSafetyError:
                        matched += 1
                        pending += 1
                        items.append(RadarScanItem(event_id, policy_id, "matched", "pending"))
                    except RadarAccessError:
                        fail_pair(event_id, policy_id, "policy_or_event_unavailable")
                    except Exception:
                        fail_pair(event_id, policy_id, "explanation_failed")
            # A late source withdrawal or event version change cannot leave a
            # run marked complete. R3/R4 getters themselves reject stale work.
            for item in list(items):
                if item.match_status == "failed":
                    continue
                try:
                    latest = self.matching_service.get_current_match(
                        item.event_id, user_id, item.policy_id,
                        include_test_data=include_test_data,
                    )
                    valid = latest is not None and latest.match_status == item.match_status
                    if not include_test_data:
                        valid = valid and self.store.get_published_event(item.event_id) is not None
                    if not valid:
                        raise RadarAccessError("Result became stale")
                except Exception:
                    if item.match_status == "matched":
                        matched -= 1
                        if item.explanation_status == "pending":
                            pending -= 1
                        if item.explanation_status == "fallback":
                            fallbacks -= 1
                            failures -= 1
                    elif item.match_status == "not_matched":
                        not_matched -= 1
                    else:
                        insufficient -= 1
                    fail_pair(item.event_id, item.policy_id, "result_stale")
                    items.remove(item)
            status: Literal["completed", "partial_failed", "failed"]
            successful = matched + not_matched + insufficient
            status = "completed" if failures == 0 else ("partial_failed" if successful else "failed")
            usage_available = real_calls > 0 and observed_usage == real_calls and missing_usage == 0
            stats = RadarScanRunStats(
                scanned_event_count=visited_events,
                matched_count=matched, not_matched_count=not_matched,
                insufficient_evidence_count=insufficient, failure_count=failures,
                explanation_fallback_count=fallbacks, explanation_pending_count=pending,
                duration_ms=int((time.monotonic() - started) * 1000),
                llm_request_count=real_calls,
                token_usage_status="available" if usage_available else "unavailable",
                llm_prompt_tokens=prompt_tokens if usage_available else None,
                llm_completion_tokens=completion_tokens if usage_available else None,
                llm_total_tokens=(prompt_tokens + completion_tokens) if usage_available else None,
            )
            self.store.finish_scan_run(
                user_id, run.scan_id, status=status,
                scanned_policy_count=len(policies),
                failed_policy_count=len(failed_policies),
                error_message=("partial_scan_failure" if failures else None),
                stats=stats,
            )
            return RadarScanResult(
                scan_id=run.scan_id, status=status,
                planned_event_count=len(events), planned_policy_count=len(policies),
                scanned_event_count=visited_events, scanned_policy_count=len(policies),
                matched_count=matched, not_matched_count=not_matched,
                insufficient_evidence_count=insufficient, failed_count=failures,
                explanation_fallback_count=fallbacks, explanation_pending_count=pending,
                llm_request_count=real_calls,
                token_usage_status=stats.token_usage_status,
                llm_prompt_tokens=stats.llm_prompt_tokens,
                llm_completion_tokens=stats.llm_completion_tokens,
                llm_total_tokens=stats.llm_total_tokens,
                duration_ms=stats.duration_ms,
                event_ids=[event.event_id for event in events], policy_ids=policies,
                items=items,
            )
        except BaseException:
            # Preserve a terminal failure record even if orchestration itself
            # aborts. Avoid persisting raw exception text, event data or keys.
            try:
                stats = RadarScanRunStats(
                    scanned_event_count=visited_events,
                    matched_count=matched, not_matched_count=not_matched,
                    insufficient_evidence_count=insufficient,
                    failure_count=failures, explanation_fallback_count=fallbacks,
                    explanation_pending_count=pending,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    llm_request_count=real_calls,
                )
                self.store.finish_scan_run(
                    user_id, run.scan_id, status="failed",
                    scanned_policy_count=len(policies),
                    failed_policy_count=len(failed_policies),
                    error_message="scan_aborted", stats=stats,
                )
            except Exception:
                pass
            raise

