"""R5 HTTP contracts with disposable accounts, events, PDFs and fake retrieval."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_store
from app.api.radar import get_radar_api_service
from app.evidence import EvidenceBuilder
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
from app.services.radar_store import RadarAccessError, RadarStore


_CLAUSE_DEFINITION = (
    "本合同为重大疾病保险。重大疾病定义：恶性肿瘤—重度须经组织病理学检查"
    "明确诊断，符合约定条件可申请重大疾病保险金。"
)
_CLAUSE_CLAIM = (
    "本合同为重大疾病保险。重大疾病保险金给付条件：首次确诊恶性肿瘤—重度后，"
    "应提交病理检查报告申请理赔。"
)
_CLAUSES = (_CLAUSE_DEFINITION, _CLAUSE_CLAIM)


class FakeRetrieval:
    def __init__(self) -> None:
        self.hits: dict[str, list[RerankedResult]] = {}
        self.calls = 0

    def retrieve_reranked(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RerankedResult]:
        self.calls += 1
        return list(self.hits.get(policy_id, []))


class FakeExplanationGenerator:
    def __init__(self) -> None:
        self.calls = 0

    def explain(self, _event: Any, match: Any) -> dict[str, Any]:
        self.calls += 1
        return {
            "association_reason": "事件讨论恶性肿瘤定义，合同原文涉及该疾病与给付条件。",
            "similar_clauses": [
                {
                    "evidence_id": evidence.evidence_id,
                    "relevance_reason": "该合同原文同时涉及事件中的疾病与条款主题。",
                }
                for evidence in match.evidences
            ],
            "limitations": ["事件中的消费者主张尚未由监管或法院确认。"],
            "action_suggestions": ["核对合同完整条款并保存诊断及理赔材料。"],
        }


@dataclass
class RadarAPICase:
    client: TestClient
    auth: AuthStore
    store: RadarStore
    storage: PolicyStorage
    chunker: DocumentChunkerService
    matching: RadarMatchingService
    explanations: RadarExplanationService
    retrieval: FakeRetrieval
    generator: FakeExplanationGenerator
    first_id: str
    first_token: str
    second_id: str
    second_token: str
    statuses: dict[str, str] = field(default_factory=dict)
    event_number: int = 0

    def headers(self, *, second: bool = False) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.second_token if second else self.first_token}"}

    def add_policy(
        self,
        policy_id: str,
        *,
        second: bool = False,
        clauses: tuple[str, ...] = _CLAUSES,
        status: str = "ready",
    ) -> None:
        self.auth.bind_policy(policy_id, self.second_id if second else self.first_id)
        self.statuses[policy_id] = status
        directory = self.storage.policy_dir(policy_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "original.pdf").write_bytes(b"%PDF-1.4\n% disposable R5 test policy\n")
        chunks = [
            DocumentChunk(
                chunk_id=f"{policy_id}-c{index:05d}",
                text=text,
                character_count=len(text),
                page_start=index + 1,
                page_end=index + 1,
            )
            for index, text in enumerate(clauses, start=1)
        ]
        manifest = ChunkedDocument(
            policy_id=policy_id,
            source_file="original.pdf",
            chunk_count=len(chunks),
            chunk_size=800,
            chunk_overlap=120,
            chunks=chunks,
        )
        target = self.chunker.chunks_path(policy_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest.model_dump(), ensure_ascii=False), encoding="utf-8")
        self.retrieval.hits[policy_id] = [
            RerankedResult(
                chunk_id=chunk.chunk_id,
                policy_id=policy_id,
                text=chunk.text,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                source_file="original.pdf",
                retrieval_score=0.05,
                retrieval_rank=index,
                reranker_score=0.9,
                rerank_rank=index,
            )
            for index, chunk in enumerate(chunks, start=1)
        ]

    def event(
        self,
        *,
        insurance_type: str = "critical_illness",
        published_at: str = "2026-10-20T08:00:00+08:00",
        event_type: str = "claim_dispute",
        publish: bool = True,
        test_data: bool = False,
    ) -> str:
        self.event_number += 1
        number = self.event_number
        is_auto = insurance_type == "auto"
        topic = "道路救援责任" if is_auto else "恶性肿瘤重大疾病定义"
        imported, _ = self.store.import_event(RadarEventInput.model_validate({
            "external_id": f"r5_http_{number:03d}",
            "title": f"{'模拟' if test_data else '保险'}{topic}争议 {number}",
            "content": (
                f"消费者讨论{topic}与理赔条件，相关主张尚未确认。"
                if not test_data else f"测试数据：消费者讨论{topic}，相关主张尚未确认。"
            ),
            "event_type": event_type,
            "published_at": published_at,
            "insurance_type": insurance_type,
            "sources": [{
                "name": "模拟测试来源" if test_data else "公开报道来源",
                "url": f"https://example.com/r5-{number}",
                "source_type": "test" if test_data else "news",
                "verification_status": "unverified",
            }],
            "is_test_data": test_data,
        }))
        analysis = {
            "summary": f"关于{topic}的消费者争议，相关主张尚未确认。",
            "insurance_type": insurance_type,
            "companies": [],
            "products": [],
            "disease_terms": [] if is_auto else ["恶性肿瘤"],
            "clause_types": ["coverage_scope"] if is_auto else ["disease_definition", "claim_condition"],
            "dispute_points": [topic],
            "keywords": ["道路救援"] if is_auto else ["恶性肿瘤", "重大疾病"],
            "consumer_impact": "可能影响消费者理解保障范围。",
            "information_basis": "consumer_allegation",
        }

        class Analyzer:
            def analyze(self, _event: Any) -> dict[str, Any]:
                return analysis

        result = RadarProcessor(self.store, Analyzer()).process_event(
            imported.event_id, include_test_data=test_data
        )
        assert result.status == "processed", result.error_code
        if publish:
            if test_data:
                with pytest.raises(RadarAccessError):
                    self.store.publish_event(imported.event_id, "test-reviewer")
            else:
                for source in imported.sources:
                    self.store.review_event_source(
                        imported.event_id, source.source_id, "source_verified", "test-reviewer"
                    )
                self.store.publish_event(imported.event_id, "test-reviewer")
        return imported.event_id

    def match(self, event_id: str, policy_id: str, *, second: bool = False):
        return self.matching.match_event_for_policy(
            event_id, self.second_id if second else self.first_id, policy_id,
        )


def _session(auth: AuthStore, phone: str) -> tuple[str, str]:
    auth.reserve_code(phone, "123456", "127.0.0.1")
    result = auth.verify_and_create_session(phone, "123456")
    assert result is not None
    token, user = result
    return token, user.id


@pytest.fixture()
def api_case(tmp_path: Path) -> RadarAPICase:
    path = tmp_path / "auth.sqlite3"
    auth = AuthStore(path)
    first_token, first_id = _session(auth, "13800138101")
    second_token, second_id = _session(auth, "13800138102")
    store = RadarStore(path, environment="development", auth_store=auth)
    storage = PolicyStorage(tmp_path / "uploads")
    chunker = DocumentChunkerService(parsed_dir=tmp_path / "parsed")
    retrieval = FakeRetrieval()
    generator = FakeExplanationGenerator()
    statuses: dict[str, str] = {}
    matching = RadarMatchingService(
        store,
        retrieval_pipeline=retrieval,
        evidence_builder=EvidenceBuilder(max_evidence_items=10),
        policy_storage=storage,
        chunker=chunker,
        status_reader=lambda policy_id: {"status": statuses.get(policy_id, "uploaded")},
    )
    explanations = RadarExplanationService(store, matching, generator=generator)
    service = RadarAPIService(
        store,
        matching,
        explanations,
        policy_storage=storage,
        status_reader=lambda policy_id: {"status": statuses.get(policy_id, "uploaded")},
    )
    app.dependency_overrides[get_auth_store] = lambda: auth
    app.dependency_overrides[get_radar_api_service] = lambda: service
    try:
        with TestClient(app) as client:
            yield RadarAPICase(
                client, auth, store, storage, chunker, matching, explanations,
                retrieval, generator, first_id, first_token, second_id, second_token,
                statuses,
            )
    finally:
        app.dependency_overrides.pop(get_auth_store, None)
        app.dependency_overrides.pop(get_radar_api_service, None)


def test_overview_never_scanned_completed_and_partial_failure(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_ready")
    case.add_policy("p_uploaded", status="uploaded")
    initial = case.client.get("/api/v1/radar/overview", headers=case.headers())
    assert initial.status_code == 200, initial.text
    assert initial.headers["cache-control"] == "private, no-store"
    assert initial.json() == {
        "radar_status": "never_scanned",
        "monitored_policy_count": 1,
        "new_related_count": 0,
        "last_scanned_at": None,
    }
    run = case.store.create_scan_run(case.first_id)
    case.store.finish_scan_run(
        case.first_id, run.scan_id, status="completed",
        scanned_policy_count=2, failed_policy_count=0,
    )
    complete = case.client.get("/api/v1/radar/overview", headers=case.headers()).json()
    assert complete["radar_status"] == "completed"
    assert complete["last_scanned_at"]
    failed = case.store.create_scan_run(case.first_id)
    case.store.finish_scan_run(
        case.first_id, failed.scan_id, status="partial_failed",
        scanned_policy_count=1, failed_policy_count=1,
    )
    partial = case.client.get("/api/v1/radar/overview", headers=case.headers()).json()
    assert partial["radar_status"] == "partial_failed"
    assert partial["last_scanned_at"] == complete["last_scanned_at"]
    failed_run = case.store.create_scan_run(case.first_id)
    case.store.finish_scan_run(
        case.first_id, failed_run.scan_id, status="failed",
        scanned_policy_count=0, failed_policy_count=2,
    )
    failed = case.client.get("/api/v1/radar/overview", headers=case.headers()).json()
    assert failed["radar_status"] == "failed"
    assert failed["last_scanned_at"] == complete["last_scanned_at"]
    other = case.client.get("/api/v1/radar/overview", headers=case.headers(second=True)).json()
    assert other["radar_status"] == "never_scanned"
    assert other["monitored_policy_count"] == 0


def test_mine_requires_current_evidence_and_industry_requires_publication(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_mine")
    related = case.event()
    matched = case.match(related, "p_mine")
    assert matched.match_status == "matched" and matched.relevance_level == "low"
    mismatch = case.event(insurance_type="auto", event_type="media_report")
    assert case.match(mismatch, "p_mine").match_status == "not_matched"
    no_evidence = case.event()
    case.retrieval.hits["p_mine"] = []
    assert case.match(no_evidence, "p_mine").match_status == "insufficient_evidence"
    pending = case.event(publish=False)
    mock = case.event(test_data=True)
    calls_before = case.retrieval.calls

    mine = case.client.get("/api/v1/radar/feed?tab=mine", headers=case.headers())
    assert mine.status_code == 200, mine.text
    assert mine.headers["cache-control"] == "private, no-store"
    assert [item["id"] for item in mine.json()["items"]] == [related]
    assert mine.json()["items"][0]["relevance"]["level"] == "low"
    assert mine.json()["items"][0]["action"]["level"] == "info"
    feed_clauses = mine.json()["items"][0]["matched_policies"][0]["clauses"]
    assert {clause["evidence_id"] for clause in feed_clauses} == {
        evidence.evidence_id for evidence in matched.evidences
    }
    assert {clause["excerpt"] for clause in feed_clauses} == {
        evidence.excerpt for evidence in matched.evidences
    }
    assert case.retrieval.calls == calls_before
    assert case.generator.calls == 0
    assert case.client.get(
        "/api/v1/radar/overview", headers=case.headers()
    ).json()["new_related_count"] == 1
    assert case.client.patch(
        f"/api/v1/radar/events/{related}/user-state",
        json={"is_read": True}, headers=case.headers(),
    ).status_code == 200
    assert case.client.get(
        "/api/v1/radar/overview", headers=case.headers()
    ).json()["new_related_count"] == 0

    industry = case.client.get("/api/v1/radar/feed?tab=industry", headers=case.headers())
    assert industry.status_code == 200, industry.text
    assert {item["id"] for item in industry.json()["items"]} == {related, mismatch, no_evidence}
    assert pending not in {item["id"] for item in industry.json()["items"]}
    assert mock not in {item["id"] for item in industry.json()["items"]}
    assert case.client.get(
        "/api/v1/radar/feed?tab=mine", headers=case.headers(second=True)
    ).json()["items"] == []


def test_detail_maps_saved_r4_explanation_and_multiple_real_evidences(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_one")
    case.add_policy("p_two")
    event_id = case.event()
    first = case.match(event_id, "p_one")
    second = case.match(event_id, "p_two")
    assert len(first.evidences) == 2 and len(second.evidences) == 2
    generated = case.explanations.explain_match(event_id, case.first_id, "p_one")
    assert generated.status == "generated" and case.generator.calls == 1
    retrieval_calls = case.retrieval.calls

    response = case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers())
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["id"] == event_id
    assert detail["summary"]
    assert detail["relevance"]["explanation_status"] == "available"
    assert detail["verification"]
    assert detail["sources"][0]["verification_status"] == "source_verified"
    assert detail["action"]["level"] == "info"
    assert {item["policy_id"] for item in detail["matched_policies"]} == {"p_one", "p_two"}
    actual_evidence = {
        evidence.evidence_id: evidence
        for match in (first, second) for evidence in match.evidences
    }
    clauses = [
        clause
        for policy in detail["matched_policies"] for clause in policy["clauses"]
    ]
    assert {clause["evidence_id"] for clause in clauses} == set(actual_evidence)
    for clause in clauses:
        evidence = actual_evidence[clause["evidence_id"]]
        assert (clause["chunk_id"], clause["page_start"], clause["page_end"], clause["excerpt"]) == (
            evidence.chunk_id, evidence.page_start, evidence.page_end, evidence.excerpt
        )
    assert "合同原文" in detail["relevance"]["explanation"]
    assert "核对合同" in " ".join(detail["action"]["guidance"])
    assert case.generator.calls == 1 and case.retrieval.calls == retrieval_calls


def test_stale_r4_explanation_falls_back_to_r3_without_model_call(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_stale_r4")
    event_id = case.event()
    match = case.match(event_id, "p_stale_r4")
    assert match.match_status == "matched"
    assert case.explanations.explain_match(event_id, case.first_id, "p_stale_r4").status == "generated"
    with sqlite3.connect(case.store.path) as db:
        db.execute(
            "UPDATE radar_match_explanations SET evidence_fingerprint='stale' WHERE event_id=?",
            (event_id,),
        )
    retrieval_calls = case.retrieval.calls
    response = case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["relevance"]["explanation_status"] == "pending"
    assert body["matched_policies"][0]["clauses"]
    assert case.generator.calls == 1 and case.retrieval.calls == retrieval_calls


def test_detail_without_r4_is_explicit_and_never_generates_during_get(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_no_explanation")
    event_id = case.event()
    match = case.match(event_id, "p_no_explanation")
    assert match.match_status == "matched"
    calls_before = case.retrieval.calls
    response = case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["relevance"]["explanation_status"] == "pending"
    assert body["matched_policies"][0]["clauses"]
    assert case.generator.calls == 0 and case.retrieval.calls == calls_before
    assert case.client.get(
        f"/api/v1/radar/events/{event_id}", headers=case.headers(second=True)
    ).json()["matched_policies"] == []


def test_user_state_partial_idempotent_and_isolated(api_case: RadarAPICase) -> None:
    case = api_case
    event_id = case.event()
    endpoint = f"/api/v1/radar/events/{event_id}/user-state"
    read = case.client.patch(endpoint, json={"is_read": True}, headers=case.headers())
    assert read.status_code == 200, read.text
    assert read.headers["cache-control"] == "private, no-store"
    assert read.json()["is_read"] is True and read.json()["is_saved"] is False
    saved = case.client.patch(endpoint, json={"is_saved": True}, headers=case.headers())
    assert saved.status_code == 200, saved.text
    assert saved.json()["is_read"] is True and saved.json()["is_saved"] is True
    duplicate = case.client.patch(endpoint, json={"is_saved": True}, headers=case.headers())
    assert duplicate.json() == saved.json()
    other = case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers(second=True))
    assert other.status_code == 200
    assert other.json()["user_state"]["is_saved"] is False
    assert case.client.patch(endpoint, json={"is_read": False}, headers=case.headers(second=True)).status_code == 200
    assert case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers()).json()["user_state"]["is_read"] is True
    for payload in ({}, {"is_saved": "yes"}, {"is_read": 1}, {"unknown": True}):
        assert case.client.patch(endpoint, json=payload, headers=case.headers()).status_code == 422


def test_unpublished_mock_and_deleted_policy_do_not_expose_private_data(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_deleting")
    visible = case.event()
    case.match(visible, "p_deleting")
    pending = case.event(publish=False)
    mock = case.event(test_data=True)
    for event_id in (pending, mock, "unknown-event"):
        assert case.client.get(f"/api/v1/radar/events/{event_id}", headers=case.headers()).status_code == 404
        assert case.client.patch(
            f"/api/v1/radar/events/{event_id}/user-state",
            json={"is_saved": True}, headers=case.headers(),
        ).status_code == 404
    assert case.client.get(f"/api/v1/radar/events/{visible}", headers=case.headers()).json()["matched_policies"]
    case.auth.unbind_policy("p_deleting", case.first_id)
    detail = case.client.get(f"/api/v1/radar/events/{visible}", headers=case.headers()).json()
    assert detail["matched_policies"] == []
    assert case.client.get("/api/v1/radar/feed?tab=mine", headers=case.headers()).json()["items"] == []

    case.add_policy("p_missing_file")
    case.match(visible, "p_missing_file")
    (case.storage.policy_dir("p_missing_file") / "original.pdf").unlink()
    detail = case.client.get(f"/api/v1/radar/events/{visible}", headers=case.headers()).json()
    assert detail["matched_policies"] == []
    assert case.client.get("/api/v1/radar/feed?tab=mine", headers=case.headers()).json()["items"] == []


def test_feed_keyset_pagination_filters_and_parameter_validation(api_case: RadarAPICase) -> None:
    case = api_case
    times = (
        "2026-10-20T08:00:00+08:00",
        "2026-10-20T08:00:00+08:00",
        "2026-10-19T08:00:00+08:00",
        "2026-10-18T08:00:00+08:00",
    )
    ids = [case.event(published_at=time) for time in times]
    observed: list[str] = []
    cursor: str | None = None
    for _ in range(4):
        params = {"tab": "industry", "limit": 1}
        if cursor:
            params["cursor"] = cursor
        response = case.client.get("/api/v1/radar/feed", params=params, headers=case.headers())
        assert response.status_code == 200, response.text
        payload = response.json()
        observed.extend(item["id"] for item in payload["items"])
        cursor = payload["next_cursor"]
    assert set(observed) == set(ids) and len(observed) == len(set(observed))
    assert cursor is None
    assert case.client.get(
        "/api/v1/radar/feed", params={"tab": "industry", "event_type": "regulation"},
        headers=case.headers(),
    ).json()["items"] == []
    for params in (
        {"tab": "unknown"}, {"limit": 0}, {"limit": 10000},
        {"cursor": "not-a-valid-cursor"}, {"event_type": "not-real"},
    ):
        assert case.client.get(
            "/api/v1/radar/feed", params=params, headers=case.headers(),
        ).status_code == 422


def test_mine_pagination_and_cursor_cannot_cross_feed_filters(api_case: RadarAPICase) -> None:
    case = api_case
    case.add_policy("p_page")
    event_ids = [
        case.event(published_at="2026-10-20T08:00:00+08:00"),
        case.event(published_at="2026-10-20T08:00:00+08:00"),
        case.event(published_at="2026-10-19T08:00:00+08:00"),
    ]
    for event_id in event_ids:
        assert case.match(event_id, "p_page").match_status == "matched"
    first = case.client.get(
        "/api/v1/radar/feed", params={"tab": "mine", "limit": 1},
        headers=case.headers(),
    )
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert cursor
    observed = [first.json()["items"][0]["id"]]
    while cursor:
        page = case.client.get(
            "/api/v1/radar/feed",
            params={"tab": "mine", "limit": 1, "cursor": cursor},
            headers=case.headers(),
        )
        assert page.status_code == 200, page.text
        observed.extend(item["id"] for item in page.json()["items"])
        cursor = page.json()["next_cursor"]
    assert len(observed) == len(event_ids) and set(observed) == set(event_ids)
    for params in (
        {"tab": "industry", "cursor": first.json()["next_cursor"]},
        {"tab": "mine", "event_type": "claim_dispute", "cursor": first.json()["next_cursor"]},
    ):
        assert case.client.get(
            "/api/v1/radar/feed", params=params, headers=case.headers(),
        ).status_code == 422


def test_authentication_no_store_and_patch_preflight(api_case: RadarAPICase) -> None:
    case = api_case
    event_id = case.event()
    for method, path in (
        ("get", "/api/v1/radar/overview"),
        ("get", "/api/v1/radar/feed"),
        ("get", f"/api/v1/radar/events/{event_id}"),
        ("patch", f"/api/v1/radar/events/{event_id}/user-state"),
    ):
        kwargs = {"json": {"is_read": True}} if method == "patch" else {}
        unauthorized = getattr(case.client, method)(path, **kwargs)
        assert unauthorized.status_code == 401
        authorized = getattr(case.client, method)(path, headers=case.headers(), **kwargs)
        assert authorized.status_code == 200, authorized.text
        assert authorized.headers["cache-control"] == "private, no-store"
    preflight = case.client.options(
        f"/api/v1/radar/events/{event_id}/user-state",
        headers={
            "Origin": "http://127.0.0.1:54321",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        },
    )
    assert preflight.status_code == 200
    assert "PATCH" in preflight.headers["access-control-allow-methods"]

