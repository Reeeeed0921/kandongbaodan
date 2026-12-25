"""Radar R4 explanations use only disposable contracts, SQLite and fake models."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from app.evidence import EvidenceBuilder
from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.schemas.radar import RadarEventInput
from app.schemas.retrieval import RerankedResult
from app.services.auth_store import AuthStore
from app.services.document_chunker import DocumentChunkerService
from app.services.policy_storage import PolicyStorage
from app.services.radar_explanation import RadarExplanationService
from app.services.radar_matching import RadarMatchingService
from app.services.radar_processor import RadarProcessor
from app.services.radar_store import RadarAccessError, RadarStore


CLAUSE = (
    "本合同为重大疾病保险。重大疾病定义：恶性肿瘤—重度须经组织病理学检查"
    "明确诊断，符合约定条件可申请重大疾病保险金。"
)


class FakeRetrieval:
    def __init__(self, hits: dict[str, list[RerankedResult]] | None = None) -> None:
        self.hits = hits or {}
        self.calls = 0

    def retrieve_reranked(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RerankedResult]:
        self.calls += 1
        return list(self.hits.get(policy_id, []))


class FakeExplanationGenerator:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[Any, Any]] = []

    def explain(self, event: Any, match: Any) -> dict[str, Any] | str:
        self.calls.append((event, match))
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            return answer(event, match)
        if answer is not None:
            return answer
        evidence = match.evidences[0]
        return {
            "association_reason": "事件讨论恶性肿瘤定义，合同中的重大疾病定义条款涉及该疾病。",
            "similar_clauses": [{
                "evidence_id": evidence.evidence_id,
                "relevance_reason": "该合同原文同时包含恶性肿瘤和重大疾病定义。",
            }],
            "limitations": ["目前仅有消费者主张，仍需核查事实与合同约定。"],
            "action_suggestions": ["核对合同完整条款，并保存诊断及理赔材料。"],
        }


@dataclass
class Case:
    path: Path
    auth: AuthStore
    store: RadarStore
    storage: PolicyStorage
    chunker: DocumentChunkerService
    user_id: str
    other_user_id: str

    def add_policy(self, policy_id: str = "p_r4", *, text: str = CLAUSE) -> None:
        self.auth.bind_policy(policy_id, self.user_id)
        policy_dir = self.storage.policy_dir(policy_id)
        policy_dir.mkdir(parents=True, exist_ok=True)
        (policy_dir / "original.pdf").write_bytes(b"%PDF-1.4\n% disposable test only\n")
        chunk = DocumentChunk(
            chunk_id=f"{policy_id}-c00001", text=text,
            character_count=len(text), page_start=2, page_end=2,
        )
        manifest = ChunkedDocument(
            policy_id=policy_id, source_file="original.pdf", chunk_count=1,
            chunk_size=800, chunk_overlap=120, chunks=[chunk],
        )
        path = self.chunker.chunks_path(policy_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(manifest.model_dump(), ensure_ascii=False), encoding="utf-8")

    def event(self, *, insurance_type: str = "critical_illness") -> str:
        is_auto = insurance_type == "auto"
        external_id = f"r4_mock_{insurance_type}_{len(self.store.list_events(include_test_data=True)) + 1}"
        imported, _ = self.store.import_event(RadarEventInput.model_validate({
            "external_id": external_id,
            "title": "模拟车险道路救援争议" if is_auto else "模拟恶性肿瘤重疾定义争议",
            "content": (
                "测试数据：讨论机动车道路救援责任，相关主张尚未确认。"
                if is_auto else "测试数据：消费者讨论恶性肿瘤重大疾病定义，指控尚未确认。"
            ),
            "event_type": "claim_dispute",
            "published_at": "2026-10-20T08:00:00+08:00",
            "insurance_type": insurance_type,
            "sources": [{
                "name": "模拟测试来源", "url": f"https://example.com/{external_id}",
                "source_type": "test", "verification_status": "unverified",
            }],
            "is_test_data": True,
        }))
        analysis = {
            "summary": (
                "模拟车险道路救援责任争议，相关主张尚未确认。"
                if is_auto else "模拟恶性肿瘤重大疾病定义争议，相关指控尚未确认。"
            ),
            "insurance_type": insurance_type,
            "companies": [], "products": [],
            "disease_terms": [] if is_auto else ["恶性肿瘤"],
            "clause_types": ["coverage_scope"] if is_auto else ["disease_definition"],
            "dispute_points": ["道路救援责任"] if is_auto else ["恶性肿瘤重大疾病定义"],
            "keywords": ["道路救援"] if is_auto else ["恶性肿瘤", "重大疾病"],
            "consumer_impact": "可能影响消费者理解保障责任。",
            "information_basis": "consumer_allegation",
        }

        class Analyzer:
            def analyze(self, _event: Any) -> dict[str, Any]:
                return analysis

        assert RadarProcessor(self.store, Analyzer()).process_event(
            imported.event_id, include_test_data=True
        ).status == "processed"
        return imported.event_id

    def matching(self, fake: FakeRetrieval) -> RadarMatchingService:
        return RadarMatchingService(
            self.store, retrieval_pipeline=fake,
            evidence_builder=EvidenceBuilder(max_evidence_items=10),
            policy_storage=self.storage, chunker=self.chunker,
            status_reader=lambda _policy_id: {"status": "ready"},
        )

    def matched(self, policy_id: str = "p_r4") -> tuple[str, RadarMatchingService]:
        self.add_policy(policy_id)
        event_id = self.event()
        hit = RerankedResult(
            chunk_id=f"{policy_id}-c00001", policy_id=policy_id, text=CLAUSE,
            page_start=2, page_end=2, source_file="original.pdf",
            retrieval_score=0.02, retrieval_rank=1, reranker_score=0.9, rerank_rank=1,
        )
        matching = self.matching(FakeRetrieval({policy_id: [hit]}))
        result = matching.match_event_for_policy(
            event_id, self.user_id, policy_id, include_test_data=True
        )
        assert result.match_status == "matched" and result.evidences
        return event_id, matching

    def explanation(self, matching: RadarMatchingService, fake: FakeExplanationGenerator) -> RadarExplanationService:
        return RadarExplanationService(self.store, matching, generator=fake)


@pytest.fixture
def case(tmp_path: Path) -> Case:
    path = tmp_path / "auth.sqlite3"
    auth = AuthStore(path)
    _, user = auth.create_mock_session()
    auth.reserve_code("13800138033", "123456", "127.0.0.1")
    session = auth.verify_and_create_session("13800138033", "123456")
    assert session is not None
    _, other = session
    return Case(
        path=path, auth=auth,
        store=RadarStore(path, environment="development", auth_store=auth),
        storage=PolicyStorage(tmp_path / "uploads"),
        chunker=DocumentChunkerService(parsed_dir=tmp_path / "parsed"),
        user_id=user.id, other_user_id=other.id,
    )


def test_matched_explanation_persists_only_real_cited_contract_data(case: Case) -> None:
    event_id, matching = case.matched()
    original_match = matching.get_current_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert original_match is not None
    fake = FakeExplanationGenerator()
    service = case.explanation(matching, fake)

    result = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)

    assert result.status == "generated" and result.record is not None
    assert result.content.event_summary == case.store.get_event(event_id, include_test_data=True).structured_analysis.summary
    assert result.content.match_status == original_match.match_status == "matched"
    assert result.content.relevance_level == original_match.relevance_level
    assert result.content.matched_topics == original_match.matched_topics
    assert result.content.association_reason
    assert result.content.limitations and result.content.action_suggestions
    cited = {item.evidence_id: item for item in original_match.evidences}
    assert set(result.content.association_evidence_ids) <= set(cited)
    assert result.content.similar_clauses
    for clause in result.content.similar_clauses:
        source = cited[clause.evidence_id]
        assert (clause.chunk_id, clause.page_start, clause.page_end, clause.section_title, clause.excerpt) == (
            source.chunk_id, source.page_start, source.page_end, source.section_title, source.excerpt
        )
    assert service.get_current_explanation(
        event_id, case.user_id, "p_r4", include_test_data=True
    ) == result.record
    assert len(fake.calls) == 1


@pytest.mark.parametrize("kind", ["not_matched", "no_evidence"])
def test_only_matched_with_existing_contract_evidence_is_eligible(case: Case, kind: str) -> None:
    case.add_policy()
    if kind == "not_matched":
        event_id = case.event(insurance_type="auto")
    else:
        event_id = case.event()
    hit = RerankedResult(
        chunk_id="p_r4-c00001", policy_id="p_r4", text=CLAUSE,
        page_start=2, page_end=2, source_file="original.pdf",
        retrieval_score=0.02, retrieval_rank=1, reranker_score=0.9, rerank_rank=1,
    )
    matching = case.matching(FakeRetrieval({"p_r4": [hit]}))
    result = matching.match_event_for_policy(event_id, case.user_id, "p_r4", include_test_data=True)
    assert result.match_status == ("not_matched" if kind == "not_matched" else "matched")
    if kind == "no_evidence":
        with sqlite3.connect(case.path) as db:
            db.execute("DELETE FROM radar_match_evidences WHERE match_id=?", (result.match_id,))
    fake = FakeExplanationGenerator()
    service = case.explanation(matching, fake)

    with pytest.raises(RadarAccessError):
        service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert fake.calls == []
    assert service.get_current_explanation(event_id, case.user_id, "p_r4", include_test_data=True) is None


@pytest.mark.parametrize("bad_answer", [
    "{not valid JSON",
    lambda _event, match: {
        "association_reason": "有关联。",
        "similar_clauses": [{"evidence_id": "invented-evidence", "relevance_reason": "伪造引用"}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "association_reason": "有关联。",
        "similar_clauses": [{
            "evidence_id": match.evidences[0].evidence_id,
            "relevance_reason": "伪造页码", "page_start": 999,
        }],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "association_reason": "有关联。",
        "similar_clauses": [{
            "evidence_id": match.evidences[0].evidence_id,
            "relevance_reason": "伪造来源", "source_file": "made-up.pdf",
        }],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "association_reason": "有关联。",
        "similar_clauses": [{"evidence_id": match.evidences[0].evidence_id, "relevance_reason": 123}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "association_reason": "事件属于高风险，相关公司已经违规。",
        "similar_clauses": [{"evidence_id": match.evidences[0].evidence_id, "relevance_reason": "有关联"}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "association_reason": "请查看第999页的相关条款。",
        "similar_clauses": [{"evidence_id": match.evidences[0].evidence_id, "relevance_reason": "有关联"}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
    lambda _event, match: {
        "event_summary": "模型自行改写的事件摘要。",
        "association_reason": "有关联。",
        "similar_clauses": [{"evidence_id": match.evidences[0].evidence_id, "relevance_reason": "有关联"}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    },
])
def test_invalid_json_citation_or_fabricated_provenance_falls_back_safely(
    case: Case, bad_answer: Any,
) -> None:
    event_id, matching = case.matched()
    fake = FakeExplanationGenerator(bad_answer)
    service = case.explanation(matching, fake)
    original = matching.get_current_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert original is not None

    result = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)

    assert result.status == "fallback" and result.record is None and result.error_code
    assert result.content.match_status == original.match_status
    assert result.content.relevance_level == original.relevance_level
    assert {item.evidence_id for item in result.content.similar_clauses} <= {
        item.evidence_id for item in original.evidences
    }
    assert all(item.page_start != 999 for item in result.content.similar_clauses)
    assert service.get_current_explanation(event_id, case.user_id, "p_r4", include_test_data=True) is None


def test_citation_from_another_owned_policy_is_not_accepted(case: Case) -> None:
    event_id, matching = case.matched("p_first")
    case.add_policy("p_second")
    second_hit = RerankedResult(
        chunk_id="p_second-c00001", policy_id="p_second", text=CLAUSE,
        page_start=2, page_end=2, source_file="original.pdf",
        retrieval_score=0.02, retrieval_rank=1, reranker_score=0.9, rerank_rank=1,
    )
    other_matching = case.matching(FakeRetrieval({"p_second": [second_hit]}))
    second = other_matching.match_event_for_policy(
        event_id, case.user_id, "p_second", include_test_data=True
    )
    foreign_id = second.evidences[0].evidence_id
    fake = FakeExplanationGenerator({
        "association_reason": "涉及合同疾病定义。",
        "similar_clauses": [{"evidence_id": foreign_id, "relevance_reason": "疾病定义相关。"}],
        "limitations": ["需核查。"], "action_suggestions": ["核查条款。"],
    })

    result = case.explanation(matching, fake).explain_match(
        event_id, case.user_id, "p_first", include_test_data=True
    )

    assert result.status == "fallback" and result.error_code == "invalid_citations"
    assert foreign_id not in result.content.association_evidence_ids
    assert all(item.policy_id == "p_first" for item in matching.get_current_match(
        event_id, case.user_id, "p_first", include_test_data=True
    ).evidences)


@pytest.mark.parametrize("failure", [TimeoutError("fake timeout"), ConnectionError("fake network failure")])
def test_llm_failure_is_recorded_and_retryable_without_changing_r3(case: Case, failure: Exception) -> None:
    event_id, matching = case.matched()
    before = matching.get_current_match(event_id, case.user_id, "p_r4", include_test_data=True)
    fake = FakeExplanationGenerator(failure, None)
    service = case.explanation(matching, fake)

    failed = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert failed.status == "fallback" and failed.error_code and failed.record is None
    with sqlite3.connect(case.path) as db:
        stored = db.execute(
            "SELECT status,error_code FROM radar_match_explanations WHERE user_id=? AND event_id=? AND policy_id=?",
            (case.user_id, event_id, "p_r4"),
        ).fetchone()
    assert stored is not None and stored[0] == "failed" and stored[1]
    retried = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert retried.status == "generated" and retried.record is not None
    after = matching.get_current_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert (before.match_id, before.match_status, before.relevance_level) == (
        after.match_id, after.match_status, after.relevance_level
    )
    assert len(fake.calls) == 2


def test_duplicate_explanation_reuses_same_record_without_second_llm_call(case: Case) -> None:
    event_id, matching = case.matched()
    fake = FakeExplanationGenerator()
    service = case.explanation(matching, fake)

    first = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    second = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)

    assert first.status == "generated" and second.status == "cached"
    assert first.record is not None and second.record is not None
    assert first.record.explanation_id == second.record.explanation_id
    assert first.record.updated_at == second.record.updated_at
    assert len(fake.calls) == 1


def test_other_user_or_deleted_policy_cannot_read_or_generate_explanation(case: Case) -> None:
    event_id, matching = case.matched()
    fake = FakeExplanationGenerator()
    service = case.explanation(matching, fake)
    assert service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True).status == "generated"

    with pytest.raises(RadarAccessError):
        service.explain_match(event_id, case.other_user_id, "p_r4", include_test_data=True)
    with pytest.raises(RadarAccessError):
        service.get_current_explanation(event_id, case.other_user_id, "p_r4", include_test_data=True)
    assert len(fake.calls) == 1

    case.auth.unbind_policy("p_r4", case.user_id)
    (case.storage.policy_dir("p_r4") / "original.pdf").unlink()
    with pytest.raises(RadarAccessError):
        service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert case.store.get_current_match_explanation(
        case.user_id, "p_r4", event_id, include_test_data=True
    ) is None


def test_event_version_change_hides_old_explanation(case: Case) -> None:
    event_id, matching = case.matched()
    fake = FakeExplanationGenerator()
    service = case.explanation(matching, fake)
    initial = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert initial.record is not None

    with sqlite3.connect(case.path) as db:
        db.execute(
            "UPDATE radar_events SET input_fingerprint=? WHERE event_id=?",
            ("changed-input-fingerprint", event_id),
        )
    assert case.store.get_current_match_explanation(
        case.user_id, "p_r4", event_id, include_test_data=True
    ) is None
    assert service.get_current_explanation(event_id, case.user_id, "p_r4", include_test_data=True) is None
    with pytest.raises(RadarAccessError):
        service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert len(fake.calls) == 1


def test_evidence_change_invalidates_old_explanation(case: Case) -> None:
    event_id, matching = case.matched()
    service = case.explanation(matching, FakeExplanationGenerator())
    initial = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert initial.record is not None
    match = matching.get_current_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert match is not None

    with sqlite3.connect(case.path) as db:
        db.execute(
            "UPDATE radar_match_evidences SET match_reason=? WHERE evidence_id=?",
            ("重新核查后的证据原因", match.evidences[0].evidence_id),
        )
    assert service.get_current_explanation(event_id, case.user_id, "p_r4", include_test_data=True) is None
    regenerated = service.explain_match(event_id, case.user_id, "p_r4", include_test_data=True)
    assert regenerated.status == "generated" and regenerated.record is not None
    assert regenerated.record.explanation_version != initial.record.explanation_version


def test_old_concurrent_llm_result_cannot_replace_new_match_version(case: Case) -> None:
    event_id, matching = case.matched()
    entered = Event()
    release = Event()

    class BlockingFake(FakeExplanationGenerator):
        def explain(self, event: Any, match: Any) -> dict[str, Any] | str:
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("test synchronization timed out")
            return super().explain(event, match)

    old_service = case.explanation(matching, BlockingFake())
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(
            old_service.explain_match, event_id, case.user_id, "p_r4", include_test_data=True
        )
        try:
            assert entered.wait(timeout=10)
            with sqlite3.connect(case.path) as db:
                db.execute(
                    "UPDATE radar_events SET input_fingerprint=?,analysis_input_fingerprint=? WHERE event_id=?",
                    ("new-r4-event-version", "new-r4-event-version", event_id),
                )
            new_match = matching.match_event_for_policy(
                event_id, case.user_id, "p_r4", include_test_data=True
            )
            assert new_match.match_status == "matched"
            new_service = case.explanation(matching, FakeExplanationGenerator())
            newer = new_service.explain_match(
                event_id, case.user_id, "p_r4", include_test_data=True
            )
            assert newer.status == "generated" and newer.record is not None
        finally:
            release.set()
        try:
            future.result(timeout=10)
        except RadarAccessError:
            pass

    current = new_service.get_current_explanation(
        event_id, case.user_id, "p_r4", include_test_data=True
    )
    assert current is not None and current.explanation_id == newer.record.explanation_id

