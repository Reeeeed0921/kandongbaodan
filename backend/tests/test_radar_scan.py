"""R6 orchestration tests: disposable SQLite, contracts and fake model providers."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_store
from app.api.radar import get_radar_api_service
from app.evidence import EvidenceBuilder
from app.llm.radar_explanation_deepseek import RadarDeepSeekExplanationGenerator
from app.main import app
from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.schemas.radar import RadarEventInput
from app.schemas.retrieval import RerankedResult
from app.services.auth_store import AuthStore
from app.services.document_chunker import DocumentChunkerService
from app.services.policy_storage import PolicyStorage
from app.services.radar_api import RadarAPIService
from app.services.radar_explanation import RadarExplanationService
from app.services.radar_matching import RadarMatchingService
from app.services.radar_processor import RadarProcessor
from app.services.radar_scan import RadarScanSafetyError, RadarScanService
from app.services.radar_store import RadarAccessError, RadarStore
from scripts.radar_scan import CLIError, _publish


CRITICAL_DEFINITION = (
    "本合同为重大疾病保险。重大疾病定义：恶性肿瘤—重度须经组织病理学检查"
    "明确诊断，符合约定条件可申请重大疾病保险金。"
)
CRITICAL_CLAIM = (
    "本合同为重大疾病保险。重大疾病保险金给付条件：首次确诊恶性肿瘤—重度后，"
    "应提交病理检查报告申请理赔。"
)
AUTO_CLAUSE = "本合同为机动车损失保险，约定车辆碰撞保障和道路救援责任。"


class FakeAnalyzer:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def analyze(self, event: Any) -> dict[str, Any]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        auto = event.insurance_type == "auto"
        return {
            "summary": (
                "关于道路救援责任的消费者争议，相关主张尚未确认。"
                if auto else "关于恶性肿瘤重大疾病定义的消费者争议，相关主张尚未确认。"
            ),
            "insurance_type": "auto" if auto else "critical_illness",
            "companies": [],
            "products": [],
            "disease_terms": [] if auto else ["恶性肿瘤"],
            "clause_types": ["coverage_scope"] if auto else ["disease_definition", "claim_condition"],
            "dispute_points": ["道路救援责任"] if auto else ["恶性肿瘤重大疾病定义"],
            "keywords": ["道路救援"] if auto else ["恶性肿瘤", "重大疾病"],
            "consumer_impact": "可能影响消费者理解合同保障与理赔条件。",
            "information_basis": "consumer_allegation",
        }


class FakeRetrieval:
    def __init__(self) -> None:
        self.hits: dict[str, list[RerankedResult]] = {}
        self.calls: list[tuple[str, str]] = []
        self.on_call: Callable[[str], None] | None = None

    def retrieve_reranked(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RerankedResult]:
        self.calls.append((policy_id, query))
        if self.on_call is not None:
            callback = self.on_call
            self.on_call = None
            callback(policy_id)
        return list(self.hits.get(policy_id, []))


class FakeExplanationGenerator:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def explain(self, _event: Any, match: Any) -> dict[str, Any]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {
            "association_reason": "事件讨论恶性肿瘤定义，合同证据涉及疾病定义及给付条件。",
            "similar_clauses": [{
                "evidence_id": evidence.evidence_id,
                "relevance_reason": "该合同证据涉及事件中的疾病和条款主题。",
            } for evidence in match.evidences],
            "limitations": ["消费者主张尚未由监管或法院确认。"],
            "action_suggestions": ["核对合同完整条款并保存诊断及理赔材料。"],
        }


def _session(auth: AuthStore, phone: str) -> tuple[str, str]:
    auth.reserve_code(phone, "123456", "127.0.0.1")
    result = auth.verify_and_create_session(phone, "123456")
    assert result is not None
    token, user = result
    return token, user.id


@dataclass
class ScanCase:
    path: Path
    auth: AuthStore
    store: RadarStore
    storage: PolicyStorage
    chunker: DocumentChunkerService
    processor: RadarProcessor
    matching: RadarMatchingService
    explanations: RadarExplanationService
    retrieval: FakeRetrieval
    analyzer: FakeAnalyzer
    generator: FakeExplanationGenerator
    first_id: str
    first_token: str
    second_id: str
    second_token: str
    statuses: dict[str, str] = field(default_factory=dict)
    event_number: int = 0

    def scan(self) -> RadarScanService:
        return RadarScanService(
            self.store,
            self.matching,
            self.explanations,
            processor=self.processor,
            policy_storage=self.storage,
            status_reader=lambda policy_id: {"status": self.statuses.get(policy_id, "uploaded")},
        )

    def add_policy(
        self, policy_id: str, *, owner: str | None = None,
        clauses: tuple[str, ...] = (CRITICAL_DEFINITION, CRITICAL_CLAIM),
        status: str = "ready",
    ) -> None:
        self.auth.bind_policy(policy_id, owner or self.first_id)
        self.statuses[policy_id] = status
        directory = self.storage.policy_dir(policy_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "original.pdf").write_bytes(b"%PDF-1.4\n% disposable R6 synthetic policy\n")
        chunks = [
            DocumentChunk(
                chunk_id=f"{policy_id}-c{index:05d}", text=text,
                character_count=len(text), page_start=index + 1, page_end=index + 1,
            ) for index, text in enumerate(clauses, start=1)
        ]
        manifest = ChunkedDocument(
            policy_id=policy_id, source_file="original.pdf", chunk_count=len(chunks),
            chunk_size=800, chunk_overlap=120, chunks=chunks,
        )
        target = self.chunker.chunks_path(policy_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest.model_dump(), ensure_ascii=False), encoding="utf-8")
        self.retrieval.hits[policy_id] = [
            RerankedResult(
                chunk_id=chunk.chunk_id, policy_id=policy_id, text=chunk.text,
                page_start=chunk.page_start, page_end=chunk.page_end,
                source_file="original.pdf", retrieval_score=0.05,
                retrieval_rank=index, reranker_score=0.9, rerank_rank=index,
            ) for index, chunk in enumerate(chunks, start=1)
        ]

    def event(
        self, *, insurance_type: str = "critical_illness", test_data: bool = True,
        process: bool = False, publish: bool = False,
    ) -> str:
        self.event_number += 1
        number = self.event_number
        auto = insurance_type == "auto"
        topic = "道路救援责任" if auto else "恶性肿瘤重大疾病定义"
        event, _ = self.store.import_event(RadarEventInput.model_validate({
            "external_id": f"r6_synthetic_{number:03d}",
            "title": f"{'模拟' if test_data else '保险'}{topic}争议 {number}",
            "content": (
                f"{'测试数据：' if test_data else ''}消费者讨论{topic}与理赔条件，"
                "相关主张尚未确认。"
            ),
            "event_type": "claim_dispute",
            "published_at": f"2026-10-{20 - number:02d}T08:00:00+08:00",
            "insurance_type": insurance_type,
            "sources": [{
                "name": "模拟测试来源" if test_data else "公开报道来源",
                "url": f"https://example.com/r6-{number}",
                "source_type": "test" if test_data else "news",
                "verification_status": "unverified",
            }],
            "is_test_data": test_data,
        }))
        if process or publish:
            result = self.processor.process_event(event.event_id, include_test_data=test_data)
            assert result.status == "processed", result.error_code
        if publish:
            for source in event.sources:
                self.store.review_event_source(
                    event.event_id, source.source_id, "source_verified", "test-human-reviewer"
                )
            self.store.publish_event(event.event_id, "test-human-reviewer")
        return event.event_id

    def headers(self, *, second: bool = False) -> dict[str, str]:
        token = self.second_token if second else self.first_token
        return {"Authorization": f"Bearer {token}"}

    def api(self) -> RadarAPIService:
        return RadarAPIService(
            self.store, self.matching, self.explanations,
            policy_storage=self.storage,
            status_reader=lambda policy_id: {"status": self.statuses.get(policy_id, "uploaded")},
        )


@pytest.fixture()
def case(tmp_path: Path) -> ScanCase:
    path = tmp_path / "auth.sqlite3"
    auth = AuthStore(path)
    first_token, first_id = _session(auth, "13800138201")
    second_token, second_id = _session(auth, "13800138202")
    store = RadarStore(path, environment="development", auth_store=auth)
    storage = PolicyStorage(tmp_path / "uploads")
    chunker = DocumentChunkerService(parsed_dir=tmp_path / "parsed")
    analyzer = FakeAnalyzer()
    retrieval = FakeRetrieval()
    generator = FakeExplanationGenerator()
    statuses: dict[str, str] = {}
    processor = RadarProcessor(store, analyzer)
    matching = RadarMatchingService(
        store, retrieval_pipeline=retrieval,
        evidence_builder=EvidenceBuilder(max_evidence_items=10),
        policy_storage=storage, chunker=chunker,
        status_reader=lambda policy_id: {"status": statuses.get(policy_id, "uploaded")},
    )
    explanations = RadarExplanationService(store, matching, generator=generator)
    return ScanCase(
        path, auth, store, storage, chunker, processor, matching, explanations,
        retrieval, analyzer, generator, first_id, first_token, second_id,
        second_token, statuses,
    )


def test_full_mock_r2_r3_r4_chain_is_isolated_from_production_feed(case: ScanCase) -> None:
    case.add_policy("p_mock")
    event_id = case.event(test_data=True)

    result = case.scan().execute(
        case.first_id, event_ids=[event_id], include_test_data=True,
    )

    assert result.status == "completed"
    assert result.scanned_event_count == 1
    assert result.scanned_policy_count == 1
    assert result.matched_count == 1
    assert result.llm_request_count == 0  # Fake calls are not paid SDK requests.
    run = case.store.get_scan_run(case.first_id, result.scan_id)
    assert run is not None and run.token_usage_status == "unavailable"
    assert run.llm_prompt_tokens is None and run.llm_completion_tokens is None
    assert case.analyzer.calls == 1
    assert case.generator.calls == 1
    event = case.store.get_event(event_id, include_test_data=True)
    assert event is not None and event.structured_analysis is not None
    match = case.matching.get_current_match(
        event_id, case.first_id, "p_mock", include_test_data=True,
    )
    assert match is not None and match.match_status == "matched" and match.evidences
    explanation = case.explanations.get_current_explanation(
        event_id, case.first_id, "p_mock", include_test_data=True,
    )
    assert explanation is not None
    assert {item.evidence_id for item in explanation.similar_clauses} <= {
        item.evidence_id for item in match.evidences
    }
    assert case.store.get_published_event(event_id) is None
    with TestClient(app) as client:
        app.dependency_overrides[get_auth_store] = lambda: case.auth
        app.dependency_overrides[get_radar_api_service] = case.api
        try:
            mine = client.get("/api/v1/radar/feed?tab=mine", headers=case.headers())
            industry = client.get("/api/v1/radar/feed?tab=industry", headers=case.headers())
            assert mine.status_code == industry.status_code == 200
            assert mine.json()["items"] == industry.json()["items"] == []
            assert client.get(
                f"/api/v1/radar/events/{event_id}", headers=case.headers(),
            ).status_code == 404
        finally:
            app.dependency_overrides.pop(get_auth_store, None)
            app.dependency_overrides.pop(get_radar_api_service, None)


def test_published_related_event_flows_through_all_four_http_endpoints(case: ScanCase) -> None:
    case.add_policy("p_feed")
    event_id = case.event(test_data=False, publish=True)
    result = case.scan().execute(case.first_id, event_ids=[event_id])
    assert result.status == "completed" and result.matched_count == 1
    retrieval_calls = len(case.retrieval.calls)
    generator_calls = case.generator.calls
    app.dependency_overrides[get_auth_store] = lambda: case.auth
    app.dependency_overrides[get_radar_api_service] = case.api
    try:
        with TestClient(app) as client:
            headers = case.headers()
            overview = client.get("/api/v1/radar/overview", headers=headers)
            mine = client.get("/api/v1/radar/feed?tab=mine", headers=headers)
            industry = client.get("/api/v1/radar/feed?tab=industry", headers=headers)
            detail = client.get(f"/api/v1/radar/events/{event_id}", headers=headers)
            changed = client.patch(
                f"/api/v1/radar/events/{event_id}/user-state",
                headers=headers, json={"is_read": True, "is_saved": True},
            )
            for response in (overview, mine, industry, detail, changed):
                assert response.status_code == 200, response.text
                assert response.headers["cache-control"] == "private, no-store"
            assert overview.json()["radar_status"] == "completed"
            assert overview.json()["last_scanned_at"]
            assert overview.json()["new_related_count"] == 1
            assert [item["id"] for item in mine.json()["items"]] == [event_id]
            assert [item["id"] for item in industry.json()["items"]] == [event_id]
            assert mine.json()["items"][0]["relevance"]["level"] == "low"
            assert mine.json()["items"][0]["action"]["level"] == "info"
            assert detail.json()["relevance"]["explanation_status"] == "available"
            assert detail.json()["matched_policies"][0]["clauses"]
            assert changed.json()["is_read"] and changed.json()["is_saved"]
            assert client.get(
                "/api/v1/radar/overview", headers=headers,
            ).json()["new_related_count"] == 0
            assert len(case.retrieval.calls) == retrieval_calls
            assert case.generator.calls == generator_calls
    finally:
        app.dependency_overrides.pop(get_auth_store, None)
        app.dependency_overrides.pop(get_radar_api_service, None)


def test_not_matched_and_insufficient_evidence_never_enter_mine(case: ScanCase) -> None:
    case.add_policy("p_irrelevant")
    unrelated = case.event(insurance_type="auto", test_data=False, publish=True)
    first = case.scan().execute(case.first_id, event_ids=[unrelated])
    assert first.status == "completed" and first.not_matched_count == 1
    no_evidence = case.event(test_data=False, publish=True)
    case.retrieval.hits["p_irrelevant"] = []
    second = case.scan().execute(case.first_id, event_ids=[no_evidence])
    assert second.status == "completed" and second.insufficient_evidence_count == 1
    assert case.matching.get_current_match(
        unrelated, case.first_id, "p_irrelevant",
    ).match_status == "not_matched"
    assert case.matching.get_current_match(
        no_evidence, case.first_id, "p_irrelevant",
    ).match_status == "insufficient_evidence"
    assert case.api().feed(case.first_id, tab="mine").items == []
    industry_ids = {item.id for item in case.api().feed(case.first_id, tab="industry").items}
    assert industry_ids == {unrelated, no_evidence}


def test_multiple_events_policies_and_other_user_are_separate(case: ScanCase) -> None:
    case.add_policy("p_one")
    case.add_policy("p_two")
    case.add_policy("p_unready", status="processing")
    case.add_policy("p_foreign", owner=case.second_id)
    event_ids = [case.event(test_data=False, publish=True) for _ in range(2)]

    result = case.scan().execute(case.first_id, event_ids=event_ids, max_events=2)

    assert result.status == "completed"
    assert result.scanned_event_count == 2
    assert result.scanned_policy_count == 2
    assert result.matched_count == 4
    cards = case.api().feed(case.first_id, tab="mine").items
    assert {item.id for item in cards} == set(event_ids)
    assert all(
        {policy.policy_id for policy in item.matched_policies} == {"p_one", "p_two"}
        for item in cards
    )
    assert case.store.list_user_matches(case.second_id) == []
    assert {policy_id for policy_id, _ in case.retrieval.calls} == {"p_one", "p_two"}


def test_repeated_scan_reuses_valid_analysis_match_and_explanation(case: ScanCase) -> None:
    case.add_policy("p_repeat")
    event_id = case.event(test_data=False, publish=True)
    first = case.scan().execute(case.first_id, event_ids=[event_id])
    assert first.status == "completed"
    match_before = case.matching.get_current_match(event_id, case.first_id, "p_repeat")
    explanation_before = case.explanations.get_current_explanation(event_id, case.first_id, "p_repeat")
    counts = (case.analyzer.calls, len(case.retrieval.calls), case.generator.calls)

    second = case.scan().execute(case.first_id, event_ids=[event_id])

    assert second.status == "completed"
    assert (case.analyzer.calls, len(case.retrieval.calls), case.generator.calls) == counts
    assert case.matching.get_current_match(event_id, case.first_id, "p_repeat").match_id == match_before.match_id
    assert case.explanations.get_current_explanation(
        event_id, case.first_id, "p_repeat",
    ).explanation_id == explanation_before.explanation_id
    assert second.llm_request_count == 0


def test_one_policy_failure_does_not_erase_another_success(case: ScanCase) -> None:
    case.add_policy("p_good")
    case.add_policy("p_bad")
    event_id = case.event(test_data=False, publish=True)
    bad_hit = case.retrieval.hits["p_bad"][0]
    case.retrieval.hits["p_bad"] = [bad_hit.model_copy(update={"policy_id": "p_foreign"})]

    result = case.scan().execute(case.first_id, event_ids=[event_id])

    assert result.status == "partial_failed"
    assert result.failed_count >= 1 and result.matched_count == 1
    good = case.matching.get_current_match(event_id, case.first_id, "p_good")
    assert good is not None and good.match_status == "matched" and good.evidences
    assert case.api().feed(case.first_id, tab="mine").items
    scan = case.store.get_scan_state(case.first_id)
    assert scan["status"] == "partial_failed"
    assert scan["last_completed_at"] is None


def test_r4_timeout_records_fallback_and_retry_can_complete(case: ScanCase) -> None:
    case.add_policy("p_fallback")
    event_id = case.event(test_data=False, publish=True)
    case.generator.error = TimeoutError("synthetic timeout")

    failed = case.scan().execute(case.first_id, event_ids=[event_id])

    assert failed.status in {"partial_failed", "failed"}
    assert failed.explanation_fallback_count == 1
    assert case.store.get_match_explanation_state(
        case.first_id, "p_fallback", event_id,
    )["status"] == "failed"
    assert case.explanations.get_current_explanation(
        event_id, case.first_id, "p_fallback",
    ) is None
    assert case.api().event_detail(event_id, case.first_id).relevance.explanation_status == "pending"
    retrieval_count = len(case.retrieval.calls)
    case.generator.error = None

    retried = case.scan().execute(case.first_id, event_ids=[event_id])

    assert retried.status == "completed" and retried.matched_count == 1
    assert len(case.retrieval.calls) == retrieval_count
    assert case.explanations.get_current_explanation(
        event_id, case.first_id, "p_fallback",
    ) is not None


def test_r2_timeout_is_persisted_and_retry_is_safe(case: ScanCase) -> None:
    case.add_policy("p_r2_retry")
    event_id = case.event(test_data=True)
    case.analyzer.error = TimeoutError("synthetic timeout")

    first = case.scan().execute(case.first_id, event_ids=[event_id], include_test_data=True)

    assert first.status == "failed" and first.failed_count >= 1
    failed_event = case.store.get_event(event_id, include_test_data=True)
    assert failed_event is not None
    assert failed_event.processing_status == "failed"
    assert failed_event.processing_error == "timeout"
    assert case.store.list_user_matches(
        case.first_id, event_id=event_id, include_test_data=True,
    ) == []
    case.analyzer.error = None

    retried = case.scan().execute(case.first_id, event_ids=[event_id], include_test_data=True)

    assert retried.status == "completed" and retried.matched_count == 1
    assert case.store.get_event(event_id, include_test_data=True).processing_status == "completed"
    assert case.store.get_scan_state(case.first_id)["last_completed_at"] is not None


def test_event_changed_mid_match_cannot_leave_current_evidence_or_complete_scan(case: ScanCase) -> None:
    case.add_policy("p_stale_event")
    event_id = case.event(test_data=False, publish=True)

    def change_event(_policy_id: str) -> None:
        with sqlite3.connect(case.path) as db:
            db.execute(
                "UPDATE radar_events SET content=?, input_fingerprint=? WHERE event_id=?",
                ("消费者更新了原始争议内容，仍待核实。", "new-input-fingerprint", event_id),
            )

    case.retrieval.on_call = change_event
    result = case.scan().execute(case.first_id, event_ids=[event_id])

    assert result.status != "completed"
    assert result.failed_count >= 1
    assert case.matching.get_current_match(event_id, case.first_id, "p_stale_event") is None
    assert case.store.get_published_event(event_id) is None
    assert case.store.get_scan_state(case.first_id)["last_completed_at"] is None


def test_policy_deleted_mid_match_cannot_publish_evidence(case: ScanCase) -> None:
    case.add_policy("p_deleted_during_scan")
    event_id = case.event(test_data=False, publish=True)

    def delete_policy(policy_id: str) -> None:
        case.auth.unbind_policy(policy_id, case.first_id)
        (case.storage.policy_dir(policy_id) / "original.pdf").unlink()

    case.retrieval.on_call = delete_policy
    result = case.scan().execute(case.first_id, event_ids=[event_id])

    assert result.status != "completed"
    assert result.failed_count >= 1
    assert case.store.list_user_matches(case.first_id, event_id=event_id) == []
    assert case.api().event_detail(event_id, case.first_id).matched_policies == []


def test_scan_cannot_cross_user_policy_ownership(case: ScanCase) -> None:
    case.add_policy("p_first_owner")
    case.add_policy("p_second_owner", owner=case.second_id)
    event_id = case.event(test_data=False, publish=True)

    first = case.scan().execute(case.first_id, event_ids=[event_id])

    assert first.status == "completed" and first.scanned_policy_count == 1
    assert case.store.list_user_matches(case.first_id, event_id=event_id)[0].policy_id == "p_first_owner"
    assert case.store.list_user_matches(case.second_id, event_id=event_id) == []
    assert case.api().feed(case.second_id, tab="mine").items == []
    second = case.scan().execute(case.second_id, event_ids=[event_id])
    assert second.status == "completed" and second.scanned_policy_count == 1
    assert case.store.list_user_matches(case.second_id, event_id=event_id)[0].policy_id == "p_second_owner"
    assert {item.policy_id for item in case.api().event_detail(
        event_id, case.first_id,
    ).matched_policies} == {"p_first_owner"}
    assert {item.policy_id for item in case.api().event_detail(
        event_id, case.second_id,
    ).matched_policies} == {"p_second_owner"}


def test_mock_and_formal_selection_are_separate(case: ScanCase) -> None:
    case.add_policy("p_separation")
    mock_id = case.event(test_data=True)
    formal_id = case.event(test_data=False, publish=True)

    formal = case.scan().execute(case.first_id)

    assert formal.status == "completed" and formal.scanned_event_count == 1
    assert case.store.get_event(mock_id, include_test_data=True).processing_status == "pending"
    assert case.matching.get_current_match(
        mock_id, case.first_id, "p_separation", include_test_data=True,
    ) is None
    assert case.matching.get_current_match(formal_id, case.first_id, "p_separation") is not None
    mock = case.scan().execute(case.first_id, include_test_data=True)
    assert mock.status == "completed" and mock.scanned_event_count == 1
    assert case.matching.get_current_match(
        mock_id, case.first_id, "p_separation", include_test_data=True,
    ) is not None
    assert {item.id for item in case.api().feed(case.first_id, tab="mine").items} == {formal_id}


def test_never_scanned_partial_failure_and_last_complete_time_are_distinct(case: ScanCase) -> None:
    case.add_policy("p_status")
    event_id = case.event(test_data=False, publish=True)
    assert case.store.get_scan_state(case.first_id) == {
        "status": "never_scanned", "latest_run": None, "last_completed_at": None,
    }
    first = case.scan().execute(case.first_id, event_ids=[event_id])
    assert first.status == "completed"
    completed_at = case.store.get_scan_state(case.first_id)["last_completed_at"]
    assert completed_at is not None
    assert case.api().overview(case.first_id).radar_status == "completed"

    second_event = case.event(test_data=False, publish=True)
    case.generator.error = TimeoutError("synthetic timeout")
    partial = case.scan().execute(case.first_id, event_ids=[second_event])
    assert partial.status in {"partial_failed", "failed"}
    assert case.store.get_scan_state(case.first_id)["last_completed_at"] == completed_at
    overview = case.api().overview(case.first_id)
    assert overview.radar_status == partial.status
    assert overview.last_scanned_at is not None
    assert overview.last_scanned_at.isoformat() == completed_at


def test_unreviewed_formal_event_cannot_be_scanned_or_published_early(case: ScanCase) -> None:
    case.add_policy("p_review")
    event_id = case.event(test_data=False, process=False, publish=False)
    with pytest.raises(RadarAccessError):
        case.store.publish_event(event_id, "test-reviewer")
    with pytest.raises(RadarScanSafetyError):
        case.scan().execute(case.first_id, event_ids=[event_id])
    assert case.store.get_event(event_id).processing_status == "pending"
    assert case.api().feed(case.first_id, tab="industry").items == []

    processed = case.processor.process_event(event_id)
    assert processed.status == "processed"
    with pytest.raises(RadarScanSafetyError):
        case.scan().execute(case.first_id, event_ids=[event_id])
    assert case.store.get_published_event(event_id) is None
    with pytest.raises(RadarAccessError, match="manual review"):
        case.store.publish_event(event_id, "test-reviewer")
    for source in case.store.get_event(event_id).sources:
        case.store.review_event_source(
            event_id, source.source_id, "source_verified", "test-reviewer"
        )
    case.store.publish_event(event_id, "test-reviewer")
    after_review = case.scan().execute(case.first_id, event_ids=[event_id])
    assert after_review.status == "completed" and after_review.scanned_event_count == 1


def test_explicit_mock_only_on_isolated_development_store(case: ScanCase) -> None:
    case.add_policy("p_mock_guard")
    event_id = case.event(test_data=True)
    with pytest.raises(RadarScanSafetyError):
        case.scan().execute(case.first_id, event_ids=[event_id])
    production = RadarStore(case.path, environment="production", auth_store=case.auth)
    production_scan = RadarScanService(
        production, case.matching, case.explanations, processor=case.processor,
        policy_storage=case.storage,
        status_reader=lambda policy_id: {"status": case.statuses.get(policy_id, "uploaded")},
    )
    with pytest.raises((ValueError, RadarAccessError)):
        production_scan.execute(case.first_id, event_ids=[event_id], include_test_data=True)


def test_dry_run_is_bounded_and_does_not_call_models_or_write_a_run(case: ScanCase) -> None:
    case.add_policy("p_dry_run")
    event_id = case.event(test_data=False, publish=True)
    baseline = (case.analyzer.calls, len(case.retrieval.calls), case.generator.calls)

    result = case.scan().execute(
        case.first_id, event_ids=[event_id], dry_run=True, max_events=1,
    )

    assert result.planned_event_count == 1
    assert (case.analyzer.calls, len(case.retrieval.calls), case.generator.calls) == baseline
    assert case.store.get_scan_state(case.first_id)["status"] == "never_scanned"
    assert case.store.list_user_matches(case.first_id, event_id=event_id) == []


def test_unreadable_policy_preflight_does_not_block_other_ready_policy(case: ScanCase) -> None:
    case.add_policy("p_healthy")
    case.add_policy("p_status_error")
    event_id = case.event(test_data=False, publish=True)

    def status_reader(policy_id: str) -> dict[str, str]:
        if policy_id == "p_status_error":
            raise OSError("synthetic unreadable status")
        return {"status": case.statuses[policy_id]}

    scanner = RadarScanService(
        case.store, case.matching, case.explanations, processor=case.processor,
        policy_storage=case.storage, status_reader=status_reader,
    )
    result = scanner.execute(case.first_id, event_ids=[event_id])

    assert result.status == "partial_failed"
    assert result.planned_policy_count == result.scanned_policy_count == 2
    assert result.matched_count == result.failed_count == 1
    assert {item.error_code for item in result.items if item.match_status == "failed"} == {
        "policy_readiness_unavailable"
    }
    assert case.matching.get_current_match(event_id, case.first_id, "p_healthy") is not None
    assert case.matching.get_current_match(event_id, case.first_id, "p_status_error") is None
    assert case.store.get_scan_state(case.first_id)["last_completed_at"] is None


def test_missing_r4_generator_keeps_evidence_and_marks_explanation_pending(case: ScanCase) -> None:
    case.add_policy("p_explanation_pending")
    event_id = case.event(test_data=False, publish=True)
    scanner = RadarScanService(
        case.store, case.matching,
        RadarExplanationService(case.store, case.matching),
        policy_storage=case.storage,
        status_reader=lambda policy_id: {"status": case.statuses[policy_id]},
    )

    result = scanner.execute(case.first_id, event_ids=[event_id])

    assert result.status == "completed"
    assert result.matched_count == result.explanation_pending_count == 1
    assert result.failed_count == 0
    assert result.items[0].explanation_status == "pending"
    assert case.matching.get_current_match(event_id, case.first_id, "p_explanation_pending") is not None
    assert case.store.get_scan_state(case.first_id)["last_completed_at"] is not None


def test_real_retrieval_requires_independent_smoke_gate(case: ScanCase, monkeypatch) -> None:
    case.add_policy("p_real_gate")
    event_id = case.event(test_data=False, publish=True)
    real_matching = RadarMatchingService(
        case.store, policy_storage=case.storage, chunker=case.chunker,
        status_reader=lambda policy_id: {"status": case.statuses[policy_id]},
    )
    scanner = RadarScanService(
        case.store, real_matching,
        RadarExplanationService(case.store, real_matching),
        policy_storage=case.storage,
        status_reader=lambda policy_id: {"status": case.statuses[policy_id]},
    )
    monkeypatch.delenv("RADAR_ENABLE_REAL_RETRIEVAL_SMOKE", raising=False)

    with pytest.raises(RadarScanSafetyError, match="Real retrieval"):
        scanner.execute(case.first_id, event_ids=[event_id])
    with pytest.raises(RadarScanSafetyError, match="Real retrieval"):
        scanner.execute(case.first_id, event_ids=[event_id], allow_real_retrieval=True)
    assert case.store.get_scan_state(case.first_id)["status"] == "never_scanned"


def test_operator_publish_requires_reviewed_source_and_two_confirmations(case: ScanCase) -> None:
    event_id = case.event(test_data=False, process=True, publish=False)
    source_id = case.store.get_event(event_id).sources[0].source_id
    arguments = SimpleNamespace(
        event_id=event_id, reviewed_by="synthetic-reviewer", execute=True,
        confirm_source_reviewed=True, confirm_content_publishable=True,
    )
    with pytest.raises(CLIError, match="Every source"):
        _publish(arguments, case.store)
    assert case.store.get_published_event(event_id) is None

    # A status imported from a JSON file is not itself a manual source review.
    with sqlite3.connect(case.path) as connection:
        connection.execute(
            "UPDATE radar_event_sources SET verification_status='source_verified' WHERE source_id=?",
            (source_id,),
        )
    with pytest.raises(CLIError, match="Every source"):
        _publish(arguments, case.store)

    case.store.review_event_source(event_id, source_id, "source_verified", "synthetic-reviewer")
    arguments.confirm_content_publishable = False
    with pytest.raises(CLIError, match="both manual"):
        _publish(arguments, case.store)
    arguments.confirm_content_publishable = True
    assert _publish(arguments, case.store) == 0
    assert case.store.get_published_event(event_id) is not None


def test_reported_sdk_tokens_are_recorded_and_cached_without_paid_calls(
    case: ScanCase, monkeypatch
) -> None:
    case.add_policy("p_token_usage")
    event_id = case.event(test_data=False, publish=True)
    monkeypatch.setenv("RADAR_ENABLE_REAL_LLM_SMOKE", "1")

    class FakeSDK:
        def __init__(self) -> None:
            self.calls = 0
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def create(self, **kwargs: Any) -> SimpleNamespace:
            self.calls += 1
            request = json.loads(kwargs["messages"][1]["content"].split("\n", 1)[1])
            clauses = [
                {"evidence_id": evidence["evidence_id"],
                 "relevance_reason": "该合同证据涉及事件讨论的疾病定义。"}
                for evidence in request["evidences"]
            ]
            content = json.dumps({
                "association_reason": "事件主题与所列合同条款有关，仍需核对完整合同。",
                "similar_clauses": clauses,
                "limitations": ["事件主张尚未由监管或法院确认。"],
                "action_suggestions": ["请核对合同完整条款。"],
            }, ensure_ascii=False)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=SimpleNamespace(prompt_tokens=20, completion_tokens=30),
            )

    sdk = FakeSDK()
    generator = RadarDeepSeekExplanationGenerator(client=sdk, max_retries=0)
    scanner = RadarScanService(
        case.store, case.matching,
        RadarExplanationService(case.store, case.matching, generator=generator),
        policy_storage=case.storage,
        status_reader=lambda policy_id: {"status": case.statuses[policy_id]},
    )
    first = scanner.execute(
        case.first_id, event_ids=[event_id], allow_real_llm=True, max_llm_requests=1,
    )
    assert first.status == "completed" and first.llm_request_count == 1
    assert first.token_usage_status == "available"
    assert (first.llm_prompt_tokens, first.llm_completion_tokens, first.llm_total_tokens) == (20, 30, 50)
    assert sdk.calls == 1

    second = scanner.execute(
        case.first_id, event_ids=[event_id], allow_real_llm=True, max_llm_requests=1,
    )
    assert second.status == "completed" and second.llm_request_count == 0
    assert second.token_usage_status == "unavailable"
    assert sdk.calls == 1


def test_packaged_offline_cli_runs_without_paid_services(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    data_dir = tmp_path / "isolated_data"
    data_dir.mkdir()
    db = data_dir / "radar_mock.sqlite3"
    env = {
        **os.environ,
        "APP_ENV": "development",
        "DATA_DIR": str(data_dir),
        "UPLOADS_DIR": str(data_dir / "uploads"),
        "PARSED_DIR": str(data_dir / "parsed"),
        "VECTOR_STORE_DIR": str(data_dir / "vector_store"),
        "DEEPSEEK_API_KEY": "",
        "RADAR_ENABLE_REAL_LLM_SMOKE": "0",
        "RADAR_ENABLE_CLOUD_RETRIEVAL_SMOKE": "0",
    }

    def invoke(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *args], cwd=root, env=env,
            capture_output=True, text=True, timeout=30, check=True,
        )

    imported = invoke(
        "scripts/radar_import.py", "test_data/radar/events.json",
        "--db", str(db), "--allow-test-data",
    )
    assert "imported=2 skipped=0 failed=0" in imported.stdout
    setup = invoke("scripts/radar_test_setup.py", "--db", str(db))
    user_id = next(
        line.removeprefix("user_id=") for line in setup.stdout.splitlines()
        if line.startswith("user_id=")
    )
    assert "retrieval=fake_only" in setup.stdout
    command = (
        "scripts/radar_scan.py", "scan", "--db", str(db), "--test-environment",
        "--user-id", user_id, "--latest", "--max-events", "2",
        "--fake-llm", "--fake-retrieval", "--execute",
    )
    first = json.loads(invoke(*command).stdout)
    second = json.loads(invoke(*command).stdout)
    assert first["status"] == second["status"] == "completed"
    assert first["matched_count"] == second["matched_count"] == 1
    assert first["not_matched_count"] == second["not_matched_count"] == 1
    assert first["llm_request_count"] == second["llm_request_count"] == 0
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM radar_policy_matches").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM radar_match_explanations").fetchone()[0] == 1
    exported = data_dir / "results.json"
    result = json.loads(invoke(
        "scripts/radar_scan.py", "export", "--db", str(db),
        "--test-environment", "--user-id", user_id,
        "--max-events", "2", "--output", str(exported),
    ).stdout)
    assert result["result_count"] == 2
    payload = json.loads(exported.read_text(encoding="utf-8"))
    assert {row["match_status"] for row in payload["results"]} == {"matched", "not_matched"}
    assert any(row["evidences"] for row in payload["results"] if row["match_status"] == "matched")
