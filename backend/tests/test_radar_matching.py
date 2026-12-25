"""Radar R3 matching contract tests using only disposable data and fake retrieval."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest

from app.evidence import EvidenceBuilder
from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.schemas.radar import RadarEventInput
from app.schemas.retrieval import RerankedResult, RetrievalResult
from app.services.auth_store import AuthStore
from app.services.document_chunker import DocumentChunkerService
from app.services.policy_storage import PolicyStorage
from app.services.radar_matching import RadarMatchingService
from app.services.radar_processor import RadarProcessor
from app.services.radar_store import RadarAccessError, RadarStore


CRITICAL_DEFINITION = (
    "本合同为重大疾病保险。重大疾病定义：恶性肿瘤—重度须经组织病理学检查明确诊断，"
    "恶性肿瘤，符合约定条件可申请重大疾病保险金。"
)
CRITICAL_CLAIM = (
    "重大疾病保险金给付条件：被保险人首次确诊恶性肿瘤—重度后，"
    "应提交病理检查报告申请理赔。"
)
CRITICAL_GENERAL = "本合同为重大疾病保险，投保人应按期缴纳保险费。"
AUTO_CLAUSE = "本保险为机动车损失保险，保障车辆碰撞造成的损失，并约定道路救援责任。"


def _hit(
    policy_id: str,
    chunk_id: str,
    text: str,
    *,
    page_start: int = 2,
    page_end: int = 2,
    source_file: str = "original.pdf",
    retrieval_rank: int = 1,
    rerank_rank: int = 1,
    retrieval_score: float = 0.99,
    reranker_score: float = 9.9,
) -> RerankedResult:
    return RerankedResult(
        chunk_id=chunk_id,
        policy_id=policy_id,
        text=text,
        page_start=page_start,
        page_end=page_end,
        source_file=source_file,
        retrieval_score=retrieval_score,
        retrieval_rank=retrieval_rank,
        reranker_score=reranker_score,
        rerank_rank=rerank_rank,
    )


class FakeRetrieval:
    """The same hits can recur for multiple queries to exercise stable deduplication."""

    def __init__(self, hits: dict[str, list[RerankedResult]] | None = None) -> None:
        self.hits = hits or {}
        self.calls: list[tuple[str, str, str, int | None]] = []
        self.rerank_failure: Exception | None = None
        self.retrieval_failure: Exception | None = None
        self.reranker = SimpleNamespace(reranker_fallback=False)

    def retrieve_reranked(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RerankedResult]:
        self.calls.append((policy_id, query, mode, top_k))
        if self.rerank_failure is not None:
            raise self.rerank_failure
        return list(self.hits.get(policy_id, []))

    def retrieve(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RetrievalResult]:
        self.calls.append((policy_id, query, mode, top_k))
        if self.retrieval_failure is not None:
            raise self.retrieval_failure
        return [
            RetrievalResult(
                chunk_id=item.chunk_id,
                policy_id=item.policy_id,
                text=item.text,
                page_start=item.page_start,
                page_end=item.page_end,
                source_file=item.source_file,
                score=item.retrieval_score,
                rank=item.retrieval_rank,
            )
            for item in self.hits.get(policy_id, [])
        ]


@dataclass
class MatchingCase:
    path: Path
    auth: AuthStore
    store: RadarStore
    storage: PolicyStorage
    chunker: DocumentChunkerService
    user_id: str
    other_user_id: str
    statuses: dict[str, str] = field(default_factory=dict)
    next_event: int = 0

    def add_policy(
        self,
        policy_id: str,
        chunks: list[tuple[str, str, int, int]],
        *,
        owner: str | None = None,
        status: str = "ready",
        original_exists: bool = True,
    ) -> None:
        self.auth.bind_policy(policy_id, owner or self.user_id)
        self.statuses[policy_id] = status
        if original_exists:
            target = self.storage.policy_dir(policy_id)
            target.mkdir(parents=True, exist_ok=True)
            (target / "original.pdf").write_bytes(b"%PDF-1.4\n% disposable test policy\n")
        items = [
            DocumentChunk(
                chunk_id=chunk_id,
                text=text,
                character_count=len(text),
                page_start=start,
                page_end=end,
            )
            for chunk_id, text, start, end in chunks
        ]
        manifest = ChunkedDocument(
            policy_id=policy_id,
            source_file="original.pdf",
            chunk_count=len(items),
            chunk_size=800,
            chunk_overlap=120,
            chunks=items,
        )
        target = self.chunker.chunks_path(policy_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(manifest.model_dump(), ensure_ascii=False), encoding="utf-8"
        )

    def event(
        self, *, insurance_type: str = "critical_illness", company: str | None = None,
        **analysis_changes: Any,
    ) -> str:
        self.next_event += 1
        if insurance_type == "auto":
            title = "模拟车险道路救援争议"
            content = "本事件为测试数据，讨论机动车损失保险及道路救援责任。"
            default_analysis: dict[str, Any] = {
                "summary": "一则模拟车险道路救援责任争议，相关主张尚未确认。",
                "insurance_type": "auto",
                "companies": [],
                "products": [],
                "disease_terms": [],
                "clause_types": ["coverage_scope"],
                "dispute_points": ["道路救援责任"],
                "keywords": ["机动车损失保险", "道路救援"],
                "consumer_impact": "可能影响消费者对道路救援责任范围的理解。",
                "information_basis": "consumer_allegation",
            }
        else:
            title = "模拟恶性肿瘤重大疾病定义争议"
            content = "本事件为测试数据，讨论恶性肿瘤的重大疾病定义和理赔条件，相关指控尚未确认。"
            default_analysis = {
                "summary": "一则模拟恶性肿瘤重大疾病定义和理赔条件争议，相关指控尚未确认。",
                "insurance_type": "critical_illness",
                "companies": [],
                "products": [],
                "disease_terms": ["恶性肿瘤"],
                "clause_types": ["disease_definition", "claim_condition"],
                "dispute_points": ["恶性肿瘤重大疾病定义", "理赔条件"],
                "keywords": ["恶性肿瘤", "重大疾病", "理赔条件"],
                "consumer_impact": "可能影响消费者理解重大疾病理赔条件。",
                "information_basis": "consumer_allegation",
            }
        if company:
            content += f" 消费者提及{company}，相关指控尚未确认。"
            default_analysis["companies"] = [company]
        default_analysis.update(analysis_changes)
        imported, _ = self.store.import_event(RadarEventInput.model_validate({
            "external_id": f"mock_match_{self.next_event:03d}",
            "title": title,
            "content": content,
            "event_type": "claim_dispute",
            "published_at": "2026-10-20T08:00:00+08:00",
            "insurance_type": insurance_type,
            "keywords": None,
            "sources": [{
                "name": "模拟测试来源",
                "url": f"https://example.com/match-{self.next_event}",
                "source_type": "test",
                "verification_status": "unverified",
            }],
            "is_test_data": True,
        }))

        class FakeAnalyzer:
            def analyze(self, _event: Any) -> dict[str, Any]:
                return default_analysis

        processed = RadarProcessor(self.store, FakeAnalyzer()).process_event(
            imported.event_id, include_test_data=True
        )
        assert processed.status == "processed"
        return imported.event_id

    def service(self, retrieval: FakeRetrieval) -> RadarMatchingService:
        return RadarMatchingService(
            self.store,
            retrieval_pipeline=retrieval,
            evidence_builder=EvidenceBuilder(max_evidence_items=10),
            policy_storage=self.storage,
            chunker=self.chunker,
            status_reader=lambda policy_id: {"status": self.statuses.get(policy_id, "uploaded")},
        )

    def match(self, service: RadarMatchingService, event_id: str, policy_id: str):
        return service.match_event_for_policy(
            event_id, self.user_id, policy_id, include_test_data=True
        )


@pytest.fixture
def case(tmp_path: Path) -> MatchingCase:
    path = tmp_path / "auth.sqlite3"
    auth = AuthStore(path)
    _, first = auth.create_mock_session()
    auth.reserve_code("13800138003", "123456", "127.0.0.1")
    second_session = auth.verify_and_create_session("13800138003", "123456")
    assert second_session is not None
    _, second = second_session
    return MatchingCase(
        path=path,
        auth=auth,
        store=RadarStore(path, environment="development", auth_store=auth),
        storage=PolicyStorage(tmp_path / "uploads"),
        chunker=DocumentChunkerService(parsed_dir=tmp_path / "parsed"),
        user_id=first.id,
        other_user_id=second.id,
    )


def test_explicit_clause_evidence_matches_and_preserves_provenance(case: MatchingCase) -> None:
    case.add_policy("p_critical", [("p_critical-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_critical": [
        _hit("p_critical", "p_critical-c00001", CRITICAL_DEFINITION)
    ]})

    result = case.match(case.service(fake), event_id, "p_critical")

    assert result.match_status == "matched"
    assert result.event_id == event_id and result.policy_id == "p_critical"
    assert result.matched_topics
    assert len(result.evidences) == 1
    evidence = result.evidences[0]
    assert evidence.chunk_id == "p_critical-c00001"
    assert (evidence.user_id, evidence.policy_id, evidence.event_id) == (
        case.user_id, "p_critical", event_id
    )
    assert evidence.page_start == evidence.page_end == 2
    assert evidence.excerpt in CRITICAL_DEFINITION
    assert evidence.match_reason
    stored = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)
    assert len(stored) == 1 and stored[0].match_status.value == "matched"
    persisted = case.store.get_match_evidences(case.user_id, stored[0].match_id, include_test_data=True)
    assert [item.chunk_id for item in persisted] == ["p_critical-c00001"]
    assert all(policy_id == "p_critical" and mode == "hybrid" for policy_id, _, mode, _ in fake.calls)
    assert 1 <= len(result.queries) <= 6
    assert len(set(result.queries)) == len(result.queries)
    assert all(len(query) <= 100 for query in result.queries)
    assert len(result.query_hits) == 1
    assert result.query_hits[0]["chunk_id"] == "p_critical-c00001"
    assert result.query_hits[0]["source_file"] == "original.pdf"
    assert (result.query_hits[0]["page_start"], result.query_hits[0]["page_end"]) == (2, 2)
    assert set(result.query_hits[0]["queries"]) == set(result.queries)
    assert result.query_hits[0]["signals"]
    assert result.retrieval_metadata["retrieval_mode"] == "hybrid"


def test_clear_insurance_type_mismatch_is_not_matched(case: MatchingCase) -> None:
    case.add_policy("p_critical", [("p_critical-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event(insurance_type="auto")
    fake = FakeRetrieval({"p_critical": [
        _hit("p_critical", "p_critical-c00001", CRITICAL_DEFINITION)
    ]})

    result = case.match(case.service(fake), event_id, "p_critical")

    assert result.match_status == "not_matched"
    assert [item.chunk_id for item in result.evidences] == ["p_critical-c00001"]


def test_no_hits_or_generic_clause_never_becomes_matched(case: MatchingCase) -> None:
    case.add_policy("p_general", [("p_general-c00001", CRITICAL_GENERAL, 2, 2)])
    event_id = case.event()

    empty = case.match(case.service(FakeRetrieval()), event_id, "p_general")
    assert empty.match_status == "insufficient_evidence"
    assert empty.evidences == []

    generic = case.match(case.service(FakeRetrieval({"p_general": [
        _hit("p_general", "p_general-c00001", CRITICAL_GENERAL,
             retrieval_score=1.0, reranker_score=100.0)
    ]})), event_id, "p_general")
    assert generic.match_status == "insufficient_evidence"
    assert generic.evidences == []


def test_shared_company_name_without_clause_connection_is_insufficient(case: MatchingCase) -> None:
    company = "模拟安信保险公司"
    text = f"本合同为重大疾病保险，由{company}承保。投保人须按期交费。"
    case.add_policy("p_company", [("p_company-c00001", text, 2, 2)])
    event_id = case.event(company=company)
    fake = FakeRetrieval({"p_company": [
        _hit("p_company", "p_company-c00001", text, reranker_score=100.0)
    ]})

    result = case.match(case.service(fake), event_id, "p_company")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []


def test_disease_and_target_clause_in_different_chunks_are_insufficient(case: MatchingCase) -> None:
    disease_only = "本合同为重大疾病保险，恶性肿瘤属于约定疾病之一。"
    clause_only = "重大疾病定义：合同约定疾病须符合医学诊断标准。"
    case.add_policy("p_split", [
        ("p_split-c00001", disease_only, 2, 2),
        ("p_split-c00002", clause_only, 3, 3),
    ])
    event_id = case.event()
    fake = FakeRetrieval({"p_split": [
        _hit("p_split", "p_split-c00001", disease_only),
        _hit("p_split", "p_split-c00002", clause_only,
             page_start=3, page_end=3, rerank_rank=2),
    ]})

    result = case.match(case.service(fake), event_id, "p_split")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []


def test_one_event_matches_multiple_ready_policies_and_skips_unready(case: MatchingCase) -> None:
    for policy_id in ("p_first", "p_second"):
        case.add_policy(policy_id, [(f"{policy_id}-c00001", CRITICAL_DEFINITION, 2, 2)])
    case.add_policy("p_unready", [("p_unready-c00001", CRITICAL_DEFINITION, 2, 2)], status="processing")
    case.add_policy("p_foreign", [("p_foreign-c00001", CRITICAL_DEFINITION, 2, 2)], owner=case.other_user_id)
    event_id = case.event()
    fake = FakeRetrieval({policy_id: [
        _hit(policy_id, f"{policy_id}-c00001", CRITICAL_DEFINITION)
    ] for policy_id in ("p_first", "p_second", "p_unready", "p_foreign")})

    results = case.service(fake).match_event_for_ready_policies(
        event_id, case.user_id, include_test_data=True
    )

    assert {item.policy_id for item in results} == {"p_first", "p_second"}
    assert all(item.result is not None and item.result.match_status == "matched" for item in results)
    assert {item[0] for item in fake.calls} == {"p_first", "p_second"}


def test_single_policy_can_hold_multiple_distinct_contract_evidences(case: MatchingCase) -> None:
    case.add_policy("p_multi", [
        ("p_multi-c00001", CRITICAL_DEFINITION, 2, 2),
        ("p_multi-c00002", CRITICAL_CLAIM, 3, 3),
    ])
    event_id = case.event()
    fake = FakeRetrieval({"p_multi": [
        _hit("p_multi", "p_multi-c00001", CRITICAL_DEFINITION),
        _hit("p_multi", "p_multi-c00002", CRITICAL_CLAIM, page_start=3, page_end=3, rerank_rank=2),
    ]})

    result = case.match(case.service(fake), event_id, "p_multi")

    assert result.match_status == "matched"
    assert {item.chunk_id for item in result.evidences} == {
        "p_multi-c00001", "p_multi-c00002"
    }


def test_other_rider_clause_cannot_borrow_main_policy_insurance_type(case: MatchingCase) -> None:
    main = "本合同为重大疾病保险，投保人应按期缴纳保险费。"
    medical_rider = "附加医疗保险条款：恶性肿瘤理赔条件以本附加险约定为准。"
    case.add_policy("p_rider", [
        ("p_rider-c00001", main, 1, 1),
        ("p_rider-c00002", medical_rider, 2, 2),
    ])
    event_id = case.event()
    fake = FakeRetrieval({"p_rider": [
        _hit("p_rider", "p_rider-c00002", medical_rider)
    ]})

    result = case.match(case.service(fake), event_id, "p_rider")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []


def test_matched_topics_and_evidence_only_include_grounded_clauses(case: MatchingCase) -> None:
    generic_claim = "本合同为重大疾病保险。保险金给付条件：申请人应提交材料。"
    case.add_policy("p_topics", [
        ("p_topics-c00001", CRITICAL_DEFINITION, 2, 2),
        ("p_topics-c00002", generic_claim, 3, 3),
    ])
    event_id = case.event()
    fake = FakeRetrieval({"p_topics": [
        _hit("p_topics", "p_topics-c00001", CRITICAL_DEFINITION),
        _hit("p_topics", "p_topics-c00002", generic_claim, page_start=3, page_end=3, rerank_rank=2),
    ]})

    result = case.match(case.service(fake), event_id, "p_topics")

    assert result.match_status == "matched"
    assert [item.chunk_id for item in result.evidences] == ["p_topics-c00001"]
    assert result.matched_topics == ["疾病定义"]


def test_multi_query_hits_are_deduplicated_by_chunk_id(case: MatchingCase) -> None:
    case.add_policy("p_dedupe", [("p_dedupe-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_dedupe": [
        _hit("p_dedupe", "p_dedupe-c00001", CRITICAL_DEFINITION)
    ]})

    result = case.match(case.service(fake), event_id, "p_dedupe")

    assert len(fake.calls) >= 2
    assert result.match_status == "matched"
    assert [item.chunk_id for item in result.evidences] == ["p_dedupe-c00001"]


@pytest.mark.parametrize(
    "tamper",
    [
        {"chunk_id": "p_bad-c99999"},
        {"chunk_id": ""},
        {"page_start": 0, "page_end": 0},
        {"page_start": 3, "page_end": 3},
        {"text": "检索结果伪造了另一段恶性肿瘤条款。"},
        {"source_file": "other.pdf"},
    ],
)
def test_invalid_retrieval_provenance_is_rejected(case: MatchingCase, tamper: dict[str, Any]) -> None:
    case.add_policy("p_bad", [("p_bad-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    payload = _hit("p_bad", "p_bad-c00001", CRITICAL_DEFINITION).model_dump()
    payload.update(tamper)
    fake = FakeRetrieval({"p_bad": [RerankedResult.model_validate(payload)]})

    result = case.match(case.service(fake), event_id, "p_bad")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []
    assert case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)[0].match_status.value != "matched"


def test_cross_policy_retrieval_hit_is_rejected(case: MatchingCase) -> None:
    case.add_policy("p_bad", [("p_bad-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_bad": [
        _hit("p_foreign", "p_bad-c00001", CRITICAL_DEFINITION)
    ]})

    with pytest.raises(RadarAccessError):
        case.match(case.service(fake), event_id, "p_bad")
    persisted = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)
    assert len(persisted) == 1
    assert persisted[0].match_status.value == "insufficient_evidence"
    assert case.store.get_match_evidences(case.user_id, persisted[0].match_id, include_test_data=True) == []


def test_user_id_cannot_override_policy_ownership(case: MatchingCase) -> None:
    case.add_policy("p_owned", [("p_owned-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_owned": [_hit("p_owned", "p_owned-c00001", CRITICAL_DEFINITION)]})

    with pytest.raises(RadarAccessError):
        case.service(fake).match_event_for_policy(
            event_id, case.other_user_id, "p_owned", include_test_data=True
        )
    assert fake.calls == []


def test_deleted_or_unbound_policy_cannot_return_stale_evidence(case: MatchingCase) -> None:
    case.add_policy("p_deleted", [("p_deleted-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_deleted": [_hit("p_deleted", "p_deleted-c00001", CRITICAL_DEFINITION)]})
    first = case.match(case.service(fake), event_id, "p_deleted")
    assert first.match_status == "matched"
    match_id = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)[0].match_id

    case.auth.unbind_policy("p_deleted", case.user_id)
    (case.storage.policy_dir("p_deleted") / "original.pdf").unlink()

    assert case.store.get_policy_match(case.user_id, match_id, include_test_data=True) is None
    assert case.store.get_match_evidences(case.user_id, match_id, include_test_data=True) == []
    with pytest.raises(RadarAccessError):
        case.match(case.service(fake), event_id, "p_deleted")


def test_retrieval_error_and_missing_index_are_not_reported_as_unrelated(case: MatchingCase) -> None:
    case.add_policy("p_error", [("p_error-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval()
    fake.rerank_failure = RuntimeError("simulated index unavailable")
    fake.retrieval_failure = RuntimeError("simulated index unavailable")

    result = case.match(case.service(fake), event_id, "p_error")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []


def test_missing_chunk_manifest_is_insufficient_and_skips_vector_search(case: MatchingCase) -> None:
    case.add_policy("p_no_index", [("p_no_index-c00001", CRITICAL_DEFINITION, 2, 2)])
    case.chunker.chunks_path("p_no_index").unlink()
    event_id = case.event()
    fake = FakeRetrieval({"p_no_index": [
        _hit("p_no_index", "p_no_index-c00001", CRITICAL_DEFINITION)
    ]})

    result = case.match(case.service(fake), event_id, "p_no_index")

    assert result.match_status == "insufficient_evidence"
    assert result.evidences == []
    assert result.retrieval_metadata["error_code"] == "missing_chunk_manifest"
    assert fake.calls == []


def test_reranker_failure_fallback_never_promotes_to_high_confidence(case: MatchingCase) -> None:
    case.add_policy("p_fallback", [("p_fallback-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_fallback": [
        _hit("p_fallback", "p_fallback-c00001", CRITICAL_DEFINITION,
             retrieval_score=1.0, reranker_score=99.0)
    ]})
    fake.reranker.reranker_fallback = True

    result = case.match(case.service(fake), event_id, "p_fallback")

    assert result.match_status == "matched"
    assert result.relevance_level == "low"
    assert result.retrieval_metadata["reranker_fallback"] is True


def test_repeated_match_is_idempotent_without_extra_retrieval(case: MatchingCase) -> None:
    case.add_policy("p_repeat", [("p_repeat-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_repeat": [_hit("p_repeat", "p_repeat-c00001", CRITICAL_DEFINITION)]})
    service = case.service(fake)

    first = case.match(service, event_id, "p_repeat")
    calls_after_first = len(fake.calls)
    first_record = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)[0]
    first_evidence = case.store.get_match_evidences(case.user_id, first_record.match_id, include_test_data=True)
    second = case.match(service, event_id, "p_repeat")
    second_record = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)[0]
    second_evidence = case.store.get_match_evidences(case.user_id, second_record.match_id, include_test_data=True)

    assert first.match_status == second.match_status == "matched"
    assert len(fake.calls) == calls_after_first
    assert second_record.match_id == first_record.match_id
    assert second_record.updated_at == first_record.updated_at
    assert [item.evidence_id for item in second_evidence] == [item.evidence_id for item in first_evidence]


def test_event_fingerprint_change_hides_old_match_and_evidence(case: MatchingCase) -> None:
    case.add_policy("p_stale", [("p_stale-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()
    fake = FakeRetrieval({"p_stale": [_hit("p_stale", "p_stale-c00001", CRITICAL_DEFINITION)]})
    first = case.match(case.service(fake), event_id, "p_stale")
    assert first.match_status == "matched"
    old = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)[0]

    with sqlite3.connect(case.path) as db:
        db.execute("UPDATE radar_events SET input_fingerprint=? WHERE event_id=?", ("new-event-input-fingerprint", event_id))

    assert case.store.get_policy_match(case.user_id, old.match_id, include_test_data=True) is None
    assert case.store.get_match_evidences(case.user_id, old.match_id, include_test_data=True) == []
    assert case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True) == []


def test_one_policy_failure_does_not_erase_other_policy_success(case: MatchingCase) -> None:
    case.add_policy("p_broken", [("p_broken-c00001", CRITICAL_DEFINITION, 2, 2)])
    case.add_policy("p_good", [("p_good-c00001", CRITICAL_DEFINITION, 2, 2)])
    event_id = case.event()

    class OneFailure(FakeRetrieval):
        def retrieve_reranked(self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None):
            if policy_id == "p_broken":
                raise RuntimeError("simulated retrieval failure")
            return super().retrieve_reranked(policy_id, query, mode, top_k)

        def retrieve(self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None):
            if policy_id == "p_broken":
                raise RuntimeError("simulated retrieval failure")
            return super().retrieve(policy_id, query, mode, top_k)

    fake = OneFailure({"p_good": [_hit("p_good", "p_good-c00001", CRITICAL_DEFINITION)]})

    results = case.service(fake).match_event_for_ready_policies(
        event_id, case.user_id, include_test_data=True
    )

    by_policy = {item.policy_id: item for item in results}
    assert by_policy["p_broken"].result is not None
    assert by_policy["p_broken"].result.match_status == "insufficient_evidence"
    assert by_policy["p_good"].result is not None
    assert by_policy["p_good"].result.match_status == "matched"
    assert {item.policy_id for item in case.store.list_user_matches(
        case.user_id, event_id=event_id, include_test_data=True
    )} == {"p_broken", "p_good"}


def test_older_concurrent_result_cannot_overwrite_new_event_version(case: MatchingCase) -> None:
    case.add_policy("p_race", [
        ("p_race-c00001", CRITICAL_DEFINITION, 2, 2),
        ("p_race-c00002", CRITICAL_CLAIM, 3, 3),
    ])
    event_id = case.event()
    entered = Event()
    release = Event()

    class BlockingOld(FakeRetrieval):
        def retrieve_reranked(self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None):
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("test synchronization failed")
            return super().retrieve_reranked(policy_id, query, mode, top_k)

    old_fake = BlockingOld({"p_race": [_hit("p_race", "p_race-c00001", CRITICAL_DEFINITION)]})
    new_fake = FakeRetrieval({"p_race": [
        _hit("p_race", "p_race-c00002", CRITICAL_CLAIM, page_start=3, page_end=3)
    ]})

    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(case.match, case.service(old_fake), event_id, "p_race")
        try:
            assert entered.wait(timeout=10)
            with sqlite3.connect(case.path) as db:
                db.execute(
                    "UPDATE radar_events SET input_fingerprint=?,analysis_input_fingerprint=? WHERE event_id=?",
                    ("new-event-version", "new-event-version", event_id),
                )
            new_result = case.match(case.service(new_fake), event_id, "p_race")
            assert new_result.match_status == "matched"
        finally:
            release.set()
        try:
            future.result(timeout=10)
        except RadarAccessError:
            pass

    records = case.store.list_user_matches(case.user_id, event_id=event_id, include_test_data=True)
    assert len(records) == 1
    evidences = case.store.get_match_evidences(case.user_id, records[0].match_id, include_test_data=True)
    assert [item.chunk_id for item in evidences] == ["p_race-c00002"]

