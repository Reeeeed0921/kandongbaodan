"""Radar R1 persistence checks; every test uses a disposable SQLite file."""

from __future__ import annotations

import sqlite3
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.radar import (
    RadarEventAnalysis,
    RadarEventInput,
    RadarExplanationClause,
    RadarExplanationContent,
)
from app.services.auth_store import AuthStore
from app.services.radar_store import (
    RadarAccessError,
    RadarConflictError,
    RadarExplanationBusy,
    RadarExplanationStaleError,
    RadarStore,
)


def _event(external_id: str = "mock_claim_001", **changes) -> RadarEventInput:
    payload = {
        "external_id": external_id,
        "title": "模拟重大疾病保险理赔争议",
        "content": "本事件为测试数据，涉及重大疾病定义条款的争议。",
        "event_type": "claim_dispute",
        "published_at": "2026-10-20T08:00:00+08:00",
        "insurance_type": "critical_illness",
        "keywords": ["重大疾病", "理赔条件"],
        "sources": [
            {
                "name": "模拟测试来源",
                "url": "https://example.com/mock-001",
                "source_type": "test",
                "verification_status": "unverified",
            }
        ],
        "is_test_data": True,
    }
    payload.update(changes)
    return RadarEventInput.model_validate(payload)


@pytest.fixture
def radar_db(tmp_path: Path):
    """Create users and ownership with the production AuthStore schema."""
    path = tmp_path / "auth.sqlite3"
    auth = AuthStore(path)
    _, first = auth.create_mock_session()
    auth.reserve_code("13800138001", "123456", "127.0.0.1")
    result = auth.verify_and_create_session("13800138001", "123456")
    assert result is not None
    _, second = result
    auth.bind_policy("first-policy", first.id)
    auth.bind_policy("first-other-policy", first.id)
    auth.bind_policy("second-policy", second.id)
    return path, auth, RadarStore(path), first.id, second.id


def test_initialization_is_repeatable_and_keeps_existing_auth_and_radar_data(radar_db) -> None:
    path, auth, store, first, _ = radar_db
    event, created = store.import_event(_event())
    assert created is True

    again = RadarStore(path)
    assert auth.owns_policy("first-policy", first)
    assert again.get_event(event.event_id, include_test_data=True).external_id == "mock_claim_001"
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "policy_owners", "radar_events", "radar_event_sources",
            "radar_policy_matches", "radar_match_evidences", "radar_user_states",
            "radar_scan_runs", "radar_match_explanations"} <= tables


def test_event_sources_round_trip_and_timezone_normalization(radar_db) -> None:
    _, _, store, _, _ = radar_db
    input_event = _event(
        sources=[
            {"name": "来源一", "url": "https://example.com/one", "source_type": "test",
             "verification_status": "unverified", "is_primary": True,
             "published_at": "2026-10-20T08:00:00+08:00"},
            {"name": "来源二", "url": "https://example.com/two", "source_type": "test",
             "verification_status": "unverified"},
        ],
    )
    event, _ = store.import_event(input_event)
    fetched = store.get_event(event.event_id, include_test_data=True)
    assert fetched is not None
    assert fetched.published_at.isoformat() == "2026-10-20T00:00:00+00:00"
    assert fetched.keywords == ["重大疾病", "理赔条件"]
    assert fetched.allegation_status == "unconfirmed"
    sources = store.get_sources(event.event_id, include_test_data=True)
    assert {source.name for source in sources} == {"来源一", "来源二"}
    assert sum(source.is_primary for source in sources) == 1
    assert all(source.event_id == event.event_id for source in sources)


def test_duplicate_event_is_idempotent_but_conflicting_content_is_rejected(radar_db) -> None:
    path, _, store, _, _ = radar_db
    original, _ = store.import_event(_event())
    duplicate, created = store.import_event(_event())
    assert created is False
    assert duplicate.event_id == original.event_id

    with pytest.raises(RadarConflictError, match="external_id"):
        store.import_event(_event(content="同一个 external_id 的冲突内容"))
    assert store.get_event(original.event_id, include_test_data=True).content == original.content
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM radar_event_sources").fetchone()[0] == 1


def test_processing_updates_enrichment_without_changing_import_identity_or_sources(radar_db) -> None:
    _, _, store, _, _ = radar_db
    event, _ = store.import_event(_event(insurance_type=None, keywords=None))
    assert [item.event_id for item in store.list_events(
        processing_status="pending", include_test_data=True
    )] == [event.event_id]

    enriched = store.update_event_processing(
        event.event_id, status="completed", insurance_type="critical_illness",
        keywords=["重大疾病"], summary="仅用于测试的中立摘要",
    )
    assert enriched.insurance_type == "critical_illness"
    assert enriched.keywords == ["重大疾病"]
    assert enriched.sources[0].verification_status == "unverified"
    assert store.import_event(_event(insurance_type=None, keywords=None))[1] is False
    assert store.list_events(processing_status="pending", include_test_data=True) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"sources": [{"name": "错误 URL", "url": "ftp://example.com/no", "source_type": "test"}]},
        {"published_at": "2026-10-20T08:00:00"},
        {"event_type": "made_up"},
        {"is_test_data": "false"},
        {"sources": []},
        {"content": ""},
    ],
)
def test_invalid_input_is_rejected_before_storage(changes) -> None:
    with pytest.raises(ValidationError):
        _event(**changes)


def test_import_rolls_back_when_a_source_insert_fails(radar_db) -> None:
    path, _, store, _, _ = radar_db
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TRIGGER reject_radar_source BEFORE INSERT ON radar_event_sources
               BEGIN SELECT RAISE(ABORT, 'test source failure'); END"""
        )
    with pytest.raises(sqlite3.DatabaseError, match="test source failure"):
        store.import_event(_event("rollback-event"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM radar_event_sources").fetchone()[0] == 0


def test_mock_events_are_hidden_by_default_and_blocked_in_production(radar_db) -> None:
    path, _, store, _, _ = radar_db
    event, _ = store.import_event(_event())
    assert store.get_event(event.event_id) is None
    assert store.get_event_by_external_id(event.external_id) is None
    assert store.get_sources(event.event_id) == []
    assert store.get_event(event.event_id, include_test_data=True) is not None
    production = RadarStore(path, environment="production")
    assert production.get_event(event.event_id, include_test_data=True) is None
    assert production.get_sources(event.event_id, include_test_data=True) == []

    with pytest.raises(ValueError):
        production.import_event(_event("production-mock"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 1
    with pytest.raises(ValidationError):
        _event(sources=[{"name": "伪已核验", "url": "https://example.com/mock",
                         "source_type": "test", "verification_status": "source_verified"}])
    with pytest.raises(ValueError, match="remain unconfirmed"):
        store.import_event(_event("false-confirmation", allegation_status="confirmed"))


def test_import_cannot_claim_source_verification(radar_db) -> None:
    path, _, store, _, _ = radar_db
    event = _event(
        "untrusted-verification",
        is_test_data=False,
        sources=[{"name": "公开来源", "url": "https://example.com/news",
                  "source_type": "news", "verification_status": "source_verified"}],
    )
    with pytest.raises(ValueError, match="verification"):
        store.import_event(event)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 0


def test_real_unverified_event_remains_visible_in_production(radar_db) -> None:
    path, _, _, _, _ = radar_db
    production = RadarStore(path, environment="production")
    event = _event(
        "real-unverified",
        is_test_data=False,
        sources=[{"name": "公开来源", "url": "https://example.com/news",
                  "source_type": "news", "verification_status": "unverified"}],
    )
    stored, created = production.import_event(event)
    assert created is True
    assert production.get_event(stored.event_id).is_test_data is False
    assert production.get_sources(stored.event_id)[0].verification_status.value == "unverified"


def _r5_real_event(external_id: str, **changes) -> RadarEventInput:
    """A non-Mock flag in a disposable database, never a production event."""
    return _event(
        external_id,
        content="临时数据库中的发布边界测试事件。",
        is_test_data=False,
        sources=[{
            "name": "待核验测试来源",
            "url": f"https://example.com/{external_id}",
            "source_type": "news",
            "verification_status": "unverified",
        }],
        **changes,
    )


def _r5_complete(store: RadarStore, event_id: str) -> None:
    analysis = RadarEventAnalysis.model_validate({
        "summary": "临时测试事件的中立摘要，争议尚未确认。",
        "insurance_type": "critical_illness",
        "companies": [],
        "products": [],
        "disease_terms": [],
        "clause_types": ["disease_definition"],
        "dispute_points": [],
        "keywords": ["重大疾病"],
        "consumer_impact": None,
        "information_basis": "consumer_allegation",
    })
    _, token = store.claim_event_for_processing(event_id)
    assert token is not None
    store.complete_event_processing(event_id, token, analysis)


def _r6_review_sources(store: RadarStore, event_id: str) -> None:
    event = store.get_event(event_id)
    assert event is not None
    for source in event.sources:
        store.review_event_source(event_id, source.source_id, "source_verified", "reviewer-1")


def test_publication_requires_distinct_review_and_current_r2_analysis(radar_db) -> None:
    path, _, store, _, _ = radar_db
    event, _ = store.import_event(_r5_real_event("r5-review"))
    assert event.publication_status.value == "pending_review"
    assert event.reviewed_at is None
    assert store.get_published_event(event.event_id) is None
    with pytest.raises(RadarAccessError, match="analysis"):
        store.publish_event(event.event_id, "reviewer-1")

    _r5_complete(store, event.event_id)
    assert store.get_published_event(event.event_id) is None
    with pytest.raises(RadarAccessError, match="manual review"):
        store.publish_event(event.event_id, "reviewer-1")
    _r6_review_sources(store, event.event_id)
    reviewed = store.publish_event(event.event_id, "reviewer-1")
    assert reviewed.publication_status.value == "published"
    assert reviewed.reviewed_by == "reviewer-1"
    assert reviewed.reviewed_at is not None
    assert reviewed.sources[0].verification_status.value == "source_verified"
    assert store.get_published_event(event.event_id) is not None
    # Revoking source provenance immediately removes a formerly published
    # event from all public reads, even before a separate withdrawal action.
    store.review_event_source(
        event.event_id, reviewed.sources[0].source_id, "unverified", "reviewer-1"
    )
    assert store.get_published_event(event.event_id) is None
    _r6_review_sources(store, event.event_id)
    assert store.get_published_event(event.event_id) is not None
    # A stale R2 analysis cannot remain visible after its original input changes.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE radar_events SET input_fingerprint=? WHERE event_id=?",
                   ("changed-input", event.event_id))
    assert store.get_published_event(event.event_id) is None
    assert store.list_published_events() == []


def test_r5_publication_migrates_existing_r1_event_rows_in_place(tmp_path: Path) -> None:
    path = tmp_path / "r1-to-r5.sqlite3"
    AuthStore(path)
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TABLE radar_events (
                event_id TEXT PRIMARY KEY, external_id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL, content TEXT NOT NULL, summary TEXT,
                event_type TEXT NOT NULL, insurance_type TEXT, keywords TEXT,
                allegation_status TEXT, published_at TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                is_test_data INTEGER NOT NULL, processing_status TEXT NOT NULL,
                input_fingerprint TEXT NOT NULL
            )"""
        )
        db.execute(
            """INSERT INTO radar_events VALUES
                ('legacy-event','legacy-external','旧事件','旧内容',NULL,'media_report',
                 NULL,NULL,NULL,'2026-10-20T00:00:00+00:00',
                 '2026-10-20T00:00:00+00:00','2026-10-20T00:00:00+00:00',
                 0,'pending','old-fingerprint')"""
        )
        db.execute(
            """CREATE TABLE radar_event_sources (
                source_id TEXT PRIMARY KEY, event_id TEXT NOT NULL,
                name TEXT NOT NULL, url TEXT NOT NULL, source_type TEXT NOT NULL,
                verification_status TEXT NOT NULL, published_at TEXT,
                is_primary INTEGER NOT NULL, UNIQUE(event_id,url)
            )"""
        )
        db.execute(
            """INSERT INTO radar_event_sources VALUES
               ('legacy-source','legacy-event','旧来源','https://example.com/legacy',
                'news','unverified',NULL,1)"""
        )
    RadarStore(path)
    RadarStore(path)
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT title,publication_status,reviewed_at,reviewed_by "
            "FROM radar_events WHERE event_id='legacy-event'"
        ).fetchone()
    assert row == ("旧事件", "pending_review", None, None)
    with sqlite3.connect(path) as db:
        source = db.execute(
            """SELECT name,url,verification_status,source_reviewed_at,source_reviewed_by
               FROM radar_event_sources WHERE source_id='legacy-source'"""
        ).fetchone()
    assert source == ("旧来源", "https://example.com/legacy", "unverified", None, None)


def test_mock_cannot_be_published_even_after_processing(radar_db) -> None:
    _, _, store, _, _ = radar_db
    event, _ = store.import_event(_event("r5-mock"))
    _, token = store.claim_event_for_processing(event.event_id, include_test_data=True)
    assert token is not None
    store.complete_event_processing(event.event_id, token, RadarEventAnalysis.model_validate({
        "summary": "模拟事件摘要。", "insurance_type": None, "companies": [], "products": [],
        "disease_terms": [], "clause_types": [], "dispute_points": [], "keywords": [],
        "consumer_impact": None, "information_basis": "consumer_allegation",
    }))
    with pytest.raises(RadarAccessError, match="publication"):
        store.publish_event(event.event_id, "reviewer-1")
    assert store.get_published_event(event.event_id) is None
    assert store.list_published_events() == []


def test_published_events_use_stable_keyset_pagination_and_filter(radar_db) -> None:
    _, _, store, _, _ = radar_db
    published = []
    for index in range(4):
        event_type = "media_report" if index == 3 else "claim_dispute"
        event, _ = store.import_event(_r5_real_event(
            f"r5-page-{index}", event_type=event_type,
            published_at="2026-10-20T08:00:00+08:00",
        ))
        _r5_complete(store, event.event_id)
        _r6_review_sources(store, event.event_id)
        published.append(store.publish_event(event.event_id, "reviewer-1"))
    unpublished, _ = store.import_event(_r5_real_event("r5-page-pending"))
    _r5_complete(store, unpublished.event_id)

    first_page = store.list_published_events(limit=2)
    second_page = store.list_published_events(
        before=(first_page[-1].published_at, first_page[-1].event_id), limit=2
    )
    assert len(first_page) == len(second_page) == 2
    assert {event.event_id for event in first_page + second_page} == {
        event.event_id for event in published
    }
    assert store.list_published_events(
        before=(second_page[-1].published_at, second_page[-1].event_id), limit=2
    ) == []
    assert len(store.list_published_events(event_type="claim_dispute")) == 3
    with pytest.raises(ValueError, match="event type"):
        store.list_published_events(event_type="unknown")
    with pytest.raises(ValueError, match="limit"):
        store.list_published_events(limit=0)
    with pytest.raises(ValueError, match="cursor"):
        store.list_published_events(before=("2026-10-20", "id"))


def test_published_user_state_is_independent_idempotent_and_withdrawal_safe(radar_db) -> None:
    path, _, store, first, second = radar_db
    event, _ = store.import_event(_r5_real_event("r5-state"))
    _r5_complete(store, event.event_id)
    with pytest.raises(RadarAccessError, match="not published"):
        store.set_published_user_state(first, event.event_id, is_read=True)
    assert store.get_published_user_state(first, event.event_id) is None

    _r6_review_sources(store, event.event_id)
    store.publish_event(event.event_id, "reviewer-1")
    first_state = store.set_published_user_state(first, event.event_id, is_read=True)
    assert first_state.is_read is True and first_state.is_saved is False
    same_state = store.set_published_user_state(first, event.event_id, is_read=True)
    assert same_state.updated_at == first_state.updated_at
    saved = store.set_published_user_state(first, event.event_id, is_saved=True)
    assert saved.is_read is True and saved.is_saved is True
    second_state = store.set_published_user_state(second, event.event_id, is_saved=True)
    assert second_state.is_read is False and second_state.is_saved is True
    assert store.get_published_user_state(first, event.event_id).is_read is True
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_user_states WHERE event_id=?",
                          (event.event_id,)).fetchone()[0] == 2

    withdrawn = store.unpublish_event(event.event_id, "reviewer-2")
    assert withdrawn.publication_status.value == "withdrawn"
    assert withdrawn.reviewed_by == "reviewer-2"
    assert store.get_published_event(event.event_id) is None
    assert store.get_published_user_state(first, event.event_id) is None
    with pytest.raises(RadarAccessError, match="not published"):
        store.set_published_user_state(first, event.event_id, is_saved=False)
    with pytest.raises(RadarAccessError, match="User"):
        store.get_published_user_state("not-a-user", event.event_id)


def _pack(policy_id: str, count: int = 2) -> EvidencePack:
    evidences = [
        EvidenceItem(
            evidence_id=f"E{index}", chunk_id=f"{policy_id}-c{index:05d}",
            policy_id=policy_id, source_file="test.pdf", page_start=index,
            page_end=index, text=f"第 {index} 条真实构建的合同证据",
            retrieval_rank=index, rerank_rank=index,
        )
        for index in range(1, count + 1)
    ]
    return EvidencePack(policy_id=policy_id, query="重大疾病定义", evidence_count=count,
                        evidences=evidences)


def test_one_event_matches_multiple_policies_with_multiple_evidences(radar_db) -> None:
    _, _, store, first, _ = radar_db
    event, _ = store.import_event(_event())
    a = store.upsert_policy_match(first, "first-policy", event.event_id, match_status="matched",
                                  relevance_score=0.91, relevance_level="high",
                                  match_reason="合同定义相关", include_test_data=True)
    b = store.upsert_policy_match(first, "first-other-policy", event.event_id,
                                  match_status="insufficient_evidence", include_test_data=True)
    assert a.match_id != b.match_id
    assert store.upsert_policy_match(first, "first-policy", event.event_id,
                                     match_status="matched", relevance_score=0.91,
                                     relevance_level="high", match_reason="合同定义相关",
                                     include_test_data=True).match_id == a.match_id
    store.save_match_evidences(first, a.match_id, _pack("first-policy"), include_test_data=True)
    evidence = store.get_match_evidences(first, a.match_id, include_test_data=True)
    assert len(evidence) == 2
    assert {item.chunk_id for item in evidence} == {
        "first-policy-c00001", "first-policy-c00002"}
    assert {item.excerpt for item in evidence} == {
        "第 1 条真实构建的合同证据", "第 2 条真实构建的合同证据"}
    assert store.get_policy_match(first, b.match_id, include_test_data=True).match_status.value == "insufficient_evidence"
    assert [item.event_id for item in store.list_user_events(first, include_test_data=True)] == [event.event_id]
    assert store.list_user_events(first) == []


def test_user_ownership_guards_match_and_evidence_reads_and_writes(radar_db) -> None:
    _, _, store, first, second = radar_db
    event, _ = store.import_event(_event())
    first_match = store.upsert_policy_match(first, "first-policy", event.event_id,
                                            match_status="matched", include_test_data=True)
    store.save_match_evidences(first, first_match.match_id, _pack("first-policy", 1),
                               include_test_data=True)
    second_match = store.upsert_policy_match(second, "second-policy", event.event_id,
                                             match_status="not_matched", include_test_data=True)
    assert second_match.match_id != first_match.match_id
    assert store.get_policy_match(second, first_match.match_id, include_test_data=True) is None
    assert store.get_match_evidences(second, first_match.match_id, include_test_data=True) == []
    with pytest.raises(RadarAccessError):
        store.upsert_policy_match(second, "first-policy", event.event_id,
                                  match_status="matched", include_test_data=True)
    with pytest.raises(RadarAccessError):
        store.save_match_evidences(second, first_match.match_id, _pack("first-policy", 1),
                                   include_test_data=True)


def test_user_states_are_independent_and_unique(radar_db) -> None:
    path, auth, store, first, second = radar_db
    event, _ = store.import_event(_event())
    with pytest.raises(RadarAccessError, match="matched policy"):
        store.set_user_state(first, event.event_id, is_saved=True, include_test_data=True)
    store.upsert_policy_match(first, "first-policy", event.event_id,
                              match_status="matched", include_test_data=True)
    store.upsert_policy_match(second, "second-policy", event.event_id,
                              match_status="matched", include_test_data=True)
    first_state = store.set_user_state(first, event.event_id, is_read=True,
                                       include_test_data=True)
    second_state = store.set_user_state(second, event.event_id, is_saved=True,
                                        include_test_data=True)
    assert first_state.is_read is True and first_state.is_saved is False
    assert second_state.is_read is False and second_state.is_saved is True
    store.set_user_state(first, event.event_id, is_saved=True, include_test_data=True)
    assert store.get_user_state(first, event.event_id, include_test_data=True).is_read is True
    assert store.get_user_state(second, event.event_id, include_test_data=True).is_saved is True
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_user_states WHERE event_id = ?",
                          (event.event_id,)).fetchone()[0] == 2
    auth.unbind_policy("first-policy", first)
    assert store.get_user_state(first, event.event_id, include_test_data=True) is None
    assert store.get_user_state(second, event.event_id, include_test_data=True).is_saved is True


def test_unbound_policy_hides_old_evidence_and_cleanup_removes_it(radar_db) -> None:
    path, auth, store, first, _ = radar_db
    event, _ = store.import_event(_event())
    match = store.upsert_policy_match(first, "first-policy", event.event_id,
                                      match_status="matched", include_test_data=True)
    store.save_match_evidences(first, match.match_id, _pack("first-policy", 1),
                               include_test_data=True)
    assert store.cleanup_policy(first, "first-policy") == 1
    assert store.get_policy_match(first, match.match_id, include_test_data=True) is None
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_match_evidences WHERE match_id = ?",
                          (match.match_id,)).fetchone()[0] == 0

    match = store.upsert_policy_match(first, "first-policy", event.event_id,
                                      match_status="matched", include_test_data=True)
    store.save_match_evidences(first, match.match_id, _pack("first-policy", 1),
                               include_test_data=True)
    auth.unbind_policy("first-policy", first)

    assert store.get_policy_match(first, match.match_id, include_test_data=True) is None
    assert store.get_match_evidences(first, match.match_id, include_test_data=True) == []
    store.cleanup_policy(first, "first-policy")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_policy_matches WHERE policy_id = ?",
                          ("first-policy",)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM radar_match_evidences WHERE match_id = ?",
                          (match.match_id,)).fetchone()[0] == 0


@pytest.mark.parametrize("changed_part", ["event_input", "r2_analysis"])
def test_legacy_readers_hide_stale_versioned_r3_match(radar_db, changed_part: str) -> None:
    path, _, store, user_id, _ = radar_db
    event, _ = store.import_event(_event())
    _, event_token = store.claim_event_for_processing(event.event_id, include_test_data=True)
    assert event_token is not None
    analysis = RadarEventAnalysis.model_validate({
        "summary": "模拟重大疾病保险理赔争议，事实仍待核实。",
        "insurance_type": "critical_illness",
        "companies": [],
        "products": [],
        "disease_terms": [],
        "clause_types": ["disease_definition", "claim_condition"],
        "dispute_points": ["重大疾病定义条款存在争议"],
        "keywords": ["重大疾病"],
        "consumer_impact": "可能影响消费者理解理赔条件。",
        "information_basis": "consumer_allegation",
    })
    store.complete_event_processing(event.event_id, event_token, analysis)
    claim = store.claim_policy_match(user_id, "first-policy", event.event_id,
                                     include_test_data=True)
    assert claim.token is not None
    match = store.commit_policy_match(
        user_id, "first-policy", event.event_id, claim.token, claim.version, "matched",
        evidence_pack=_pack("first-policy", 1), matched_topics=["重大疾病定义"],
        match_reason="合同条款涉及事件争议的疾病定义", relevance_level="medium",
        query_hits=[{"chunk_id": "first-policy-c00001"}], retrieval_metadata={},
        match_reasons={"first-policy-c00001": "合同原文涉及疾病定义"},
        section_titles={"first-policy-c00001": "重大疾病定义"},
        include_test_data=True,
    )
    store.set_user_state(user_id, event.event_id, is_saved=True, include_test_data=True)
    bundle = store.get_current_match_bundle(user_id, "first-policy", event.event_id,
                                            include_test_data=True)
    assert bundle is not None
    assert bundle[0].match_id == match.match_id
    assert len(bundle[1]) == 1
    assert bundle[1][0].chunk_id == "first-policy-c00001"
    assert bundle[1][0].user_id == user_id
    with pytest.raises(RadarAccessError, match="Versioned R3"):
        store.upsert_policy_match(user_id, "first-policy", event.event_id,
                                  match_status="not_matched", include_test_data=True)
    with pytest.raises(RadarAccessError, match="Versioned R3"):
        store.save_match_evidences(user_id, match.match_id, _pack("first-policy", 1),
                                   include_test_data=True)
    assert store.get_policy_match(user_id, match.match_id, include_test_data=True)
    assert store.list_user_matches(user_id, include_test_data=True)
    assert store.list_user_events(user_id, include_test_data=True)
    assert store.get_match_evidences(user_id, match.match_id, include_test_data=True)
    assert store.get_user_state(user_id, event.event_id, include_test_data=True)

    with sqlite3.connect(path) as db:
        if changed_part == "event_input":
            db.execute(
                "UPDATE radar_events SET content=?,input_fingerprint=? WHERE event_id=?",
                ("更新后的事件内容", "new-input-fingerprint", event.event_id),
            )
        else:
            updated = analysis.model_dump(mode="json")
            updated["summary"] = "更新后的结构化摘要。"
            db.execute(
                "UPDATE radar_events SET structured_analysis=? WHERE event_id=?",
                (json.dumps(updated, ensure_ascii=False), event.event_id),
            )

    assert store.get_current_policy_match(user_id, "first-policy", event.event_id,
                                          include_test_data=True) is None
    assert store.get_current_match_bundle(user_id, "first-policy", event.event_id,
                                          include_test_data=True) is None
    assert store.get_policy_match(user_id, match.match_id, include_test_data=True) is None
    assert store.list_user_matches(user_id, include_test_data=True) == []
    assert store.list_user_events(user_id, include_test_data=True) == []
    assert store.get_match_evidences(user_id, match.match_id, include_test_data=True) == []
    assert store.get_user_state(user_id, event.event_id, include_test_data=True) is None
    with pytest.raises(RadarAccessError, match="matched policy"):
        store.set_user_state(user_id, event.event_id, is_saved=True, include_test_data=True)


def _r4_source(store: RadarStore, user_id: str) -> str:
    event, _ = store.import_event(_event())
    _, event_token = store.claim_event_for_processing(event.event_id, include_test_data=True)
    assert event_token is not None
    analysis = RadarEventAnalysis.model_validate({
        "summary": "模拟重疾理赔争议，投诉尚未经监管或司法确认。",
        "insurance_type": "critical_illness",
        "companies": [],
        "products": [],
        "disease_terms": ["恶性肿瘤"],
        "clause_types": ["disease_definition"],
        "dispute_points": ["疾病定义存在争议"],
        "keywords": ["恶性肿瘤"],
        "consumer_impact": "可能影响理赔条件的理解。",
        "information_basis": "consumer_allegation",
    })
    store.complete_event_processing(event.event_id, event_token, analysis)
    match_claim = store.claim_policy_match(
        user_id, "first-policy", event.event_id, include_test_data=True
    )
    assert match_claim.token is not None
    store.commit_policy_match(
        user_id, "first-policy", event.event_id, match_claim.token, match_claim.version,
        "matched", evidence_pack=_pack("first-policy", 2),
        matched_topics=["疾病定义"], match_reason="合同疾病定义与事件主题相关",
        relevance_level="medium", query_hits=[], retrieval_metadata={},
        match_reasons={"first-policy-c00001": "对应疾病定义"},
        section_titles={"first-policy-c00001": "重大疾病定义"},
        include_test_data=True,
    )
    return event.event_id


def _r4_content(claim) -> RadarExplanationContent:
    evidence = claim.evidences[0]
    return RadarExplanationContent(
        event_summary=claim.event.structured_analysis.summary,
        association_reason="事件讨论疾病定义，合同第一个证据涉及该定义。",
        association_evidence_ids=[evidence.evidence_id],
        similar_clauses=[RadarExplanationClause(
            evidence_id=evidence.evidence_id,
            relevance_reason="该证据涉及疾病定义，具体理赔仍须结合事实核查。",
            chunk_id=evidence.chunk_id,
            page_start=evidence.page_start,
            page_end=evidence.page_end,
            section_title=evidence.section_title,
            excerpt=evidence.excerpt,
        )],
        limitations=["投诉仅为单方主张，无法据此认定保险公司违规。"],
        action_suggestions=["核对完整合同及理赔申请材料。"],
        match_status=claim.match.match_status.value,
        relevance_level=claim.match.relevance_level,
        matched_topics=claim.match.matched_topics,
    )


def test_r4_explanation_claim_complete_idempotent_and_preserves_match(radar_db) -> None:
    path, _, store, first, second = radar_db
    event_id = _r4_source(store, first)
    before = store.get_current_policy_match(first, "first-policy", event_id,
                                            include_test_data=True)
    claim = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    assert claim.token is not None
    with pytest.raises(RadarExplanationBusy):
        store.claim_match_explanation(first, "first-policy", event_id,
                                      include_test_data=True)
    completed = store.complete_match_explanation(
        first, "first-policy", event_id, claim.token, claim.version,
        _r4_content(claim), include_test_data=True,
    )
    assert completed.match_status == "matched"
    assert completed.relevance_level == "medium"
    assert completed.similar_clauses[0].evidence_id == claim.evidences[0].evidence_id
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) == completed
    repeated = store.claim_match_explanation(first, "first-policy", event_id,
                                             include_test_data=True)
    assert repeated.token is None and repeated.current == completed
    assert RadarStore(path).get_current_match_explanation(
        first, "first-policy", event_id, include_test_data=True
    ) == completed
    assert store.get_current_policy_match(first, "first-policy", event_id,
                                          include_test_data=True) == before
    assert store.get_current_match_explanation(second, "first-policy", event_id,
                                               include_test_data=True) is None
    with pytest.raises(RadarAccessError):
        store.claim_match_explanation(second, "first-policy", event_id,
                                      include_test_data=True)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_match_explanations").fetchone()[0] == 1


def test_r4_rejects_forged_citation_and_copied_provenance(radar_db) -> None:
    _, _, store, first, _ = radar_db
    event_id = _r4_source(store, first)
    claim = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    content = _r4_content(claim)
    forged_clause = content.similar_clauses[0].model_copy(
        update={"evidence_id": "not-an-evidence-id"}
    )
    forged = content.model_copy(update={
        "association_evidence_ids": ["not-an-evidence-id"],
        "similar_clauses": [forged_clause],
    })
    with pytest.raises(ValueError, match="unknown evidence ID"):
        store.complete_match_explanation(first, "first-policy", event_id,
                                         claim.token, claim.version, forged,
                                         include_test_data=True)
    bad_clause = content.similar_clauses[0].model_copy(update={"page_start": 99, "page_end": 99})
    with pytest.raises(ValueError, match="provenance"):
        store.complete_match_explanation(first, "first-policy", event_id,
                                         claim.token, claim.version,
                                         content.model_copy(update={"similar_clauses": [bad_clause]}),
                                         include_test_data=True)
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None


@pytest.mark.parametrize("unsafe_text", [
    "合同第99页明确约定必然赔付。",
    "来源 https://example.com/fabricated 已确认违法。",
    "合同原文“保证赔付”说明风险等级很高。",
])
def test_r4_store_rejects_unsupported_prose_even_with_valid_evidence(radar_db, unsafe_text: str) -> None:
    _, _, store, first, _ = radar_db
    event_id = _r4_source(store, first)
    claim = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    unsafe = _r4_content(claim).model_copy(update={"association_reason": unsafe_text})
    with pytest.raises(ValueError, match="unsupported source or risk claims"):
        store.complete_match_explanation(first, "first-policy", event_id,
                                         claim.token, claim.version, unsafe,
                                         include_test_data=True)
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None


def test_r4_failure_retry_and_old_token_cannot_overwrite(radar_db) -> None:
    _, _, store, first, _ = radar_db
    event_id = _r4_source(store, first)
    first_claim = store.claim_match_explanation(first, "first-policy", event_id,
                                                include_test_data=True)
    store.fail_match_explanation(first, "first-policy", event_id,
                                 first_claim.token, first_claim.version, "timeout",
                                 include_test_data=True)
    state = store.get_match_explanation_state(first, "first-policy", event_id,
                                               include_test_data=True)
    assert state["status"] == "failed" and state["error_code"] == "timeout"
    assert state["attempt_count"] == 1
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None
    second_claim = store.claim_match_explanation(first, "first-policy", event_id,
                                                 include_test_data=True)
    assert second_claim.token != first_claim.token
    assert store.get_match_explanation_state(first, "first-policy", event_id,
                                             include_test_data=True)["attempt_count"] == 2
    with pytest.raises(RadarExplanationStaleError):
        store.complete_match_explanation(first, "first-policy", event_id,
                                         first_claim.token, first_claim.version,
                                         _r4_content(first_claim), include_test_data=True)
    store.complete_match_explanation(first, "first-policy", event_id,
                                     second_claim.token, second_claim.version,
                                     _r4_content(second_claim), include_test_data=True)


def test_r4_evidence_change_invalidates_old_result_and_stale_worker(radar_db) -> None:
    path, auth, store, first, _ = radar_db
    event_id = _r4_source(store, first)
    claim = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    store.complete_match_explanation(first, "first-policy", event_id,
                                     claim.token, claim.version, _r4_content(claim),
                                     include_test_data=True)
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is not None
    with sqlite3.connect(path) as db:
        db.execute("UPDATE radar_match_evidences SET excerpt=? WHERE evidence_id=?",
                   ("合同条款已更新", claim.evidences[0].evidence_id))
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None
    newer = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    assert newer.version != claim.version
    assert newer.evidences[0].excerpt == "合同条款已更新"
    with pytest.raises(RadarExplanationStaleError):
        store.complete_match_explanation(first, "first-policy", event_id,
                                         claim.token, claim.version, _r4_content(claim),
                                         include_test_data=True)
    store.complete_match_explanation(first, "first-policy", event_id,
                                     newer.token, newer.version, _r4_content(newer),
                                     include_test_data=True)
    auth.unbind_policy("first-policy", first)
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM radar_match_explanations").fetchone()[0] == 0


@pytest.mark.parametrize("tamper", ["evidence_id", "page", "excerpt", "summary", "level"])
def test_r4_completed_content_is_rechecked_against_current_source(radar_db, tamper: str) -> None:
    path, _, store, first, _ = radar_db
    event_id = _r4_source(store, first)
    claim = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    store.complete_match_explanation(first, "first-policy", event_id,
                                     claim.token, claim.version, _r4_content(claim),
                                     include_test_data=True)
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT content FROM radar_match_explanations WHERE event_id=?", (event_id,)
        ).fetchone()
        content = json.loads(row[0])
        if tamper == "evidence_id":
            content["association_evidence_ids"] = ["fabricated-evidence-id"]
            content["similar_clauses"][0]["evidence_id"] = "fabricated-evidence-id"
        elif tamper == "page":
            content["similar_clauses"][0]["page_start"] = 99
            content["similar_clauses"][0]["page_end"] = 99
        elif tamper == "excerpt":
            content["similar_clauses"][0]["excerpt"] = "伪造的合同原文"
        elif tamper == "summary":
            content["event_summary"] = "未经核实的新事实"
        else:
            content["relevance_level"] = "high"
        db.execute(
            "UPDATE radar_match_explanations SET content=? WHERE event_id=?",
            (json.dumps(content, ensure_ascii=False), event_id),
        )
    assert store.get_current_match_explanation(first, "first-policy", event_id,
                                               include_test_data=True) is None
    retry = store.claim_match_explanation(first, "first-policy", event_id,
                                          include_test_data=True)
    assert retry.current is None and retry.token is not None


def test_scan_state_tracks_full_completion_without_promoting_partial_failure(radar_db) -> None:
    _, _, store, first, second = radar_db
    initial = store.get_scan_state(first)
    assert initial["status"] == "never_scanned"
    run = store.create_scan_run(first)
    assert run.status == "running"
    assert store.get_scan_state(second)["status"] == "never_scanned"
    with pytest.raises(ValueError):
        store.finish_scan_run(first, run.scan_id, status="completed",
                              scanned_policy_count=1, failed_policy_count=1)
    assert store.get_scan_run(first, run.scan_id).status == "running"
    partial = store.finish_scan_run(first, run.scan_id, status="partial_failed",
                                     scanned_policy_count=1, failed_policy_count=1,
                                     error_message="one policy failed")
    assert partial.status == "partial_failed"
    assert partial.finished_at is not None
    assert store.get_scan_state(first)["last_completed_at"] is None

    complete = store.create_scan_run(first)
    with pytest.raises(ValueError, match="every currently owned policy"):
        store.finish_scan_run(first, complete.scan_id, status="completed",
                              scanned_policy_count=1, failed_policy_count=0)
    assert store.get_scan_run(first, complete.scan_id).status == "running"
    finished = store.finish_scan_run(first, complete.scan_id, status="completed",
                                      scanned_policy_count=2, failed_policy_count=0)
    assert finished.status == "completed"
    completion_time = store.get_scan_state(first)["last_completed_at"]
    assert completion_time is not None
    failed = store.create_scan_run(first)
    store.finish_scan_run(first, failed.scan_id, status="failed", scanned_policy_count=0,
                          failed_policy_count=2, error_message="scan failed")
    assert store.get_scan_state(first)["last_completed_at"] == completion_time


def _scan_stats(**changes) -> dict:
    stats = {
        "scanned_event_count": 1,
        "matched_count": 1,
        "not_matched_count": 0,
        "insufficient_evidence_count": 0,
        "failure_count": 0,
        "explanation_fallback_count": 0,
        "explanation_pending_count": 0,
        "duration_ms": 125,
        "llm_request_count": 0,
        "token_usage_status": "unavailable",
    }
    stats.update(changes)
    return stats


def test_planned_scan_counts_only_selected_ready_policies_and_actual_usage(radar_db) -> None:
    _, _, store, first, _ = radar_db
    # The user owns two policies, while R6 intentionally plans only one ready policy.
    run = store.create_scan_run(
        first, planned_event_count=1, planned_policy_count=1, planned_task_count=1,
    )
    finished = store.finish_scan_run(
        first, run.scan_id, status="completed", scanned_policy_count=1,
        failed_policy_count=0,
        stats=_scan_stats(llm_request_count=1, token_usage_status="available",
                          llm_prompt_tokens=17, llm_completion_tokens=9,
                          llm_total_tokens=26),
    )
    assert finished.status == "completed"
    assert finished.planned_task_count == 1
    assert finished.scanned_event_count == 1
    assert finished.matched_count == 1
    assert finished.duration_ms == 125
    assert finished.llm_total_tokens == 26
    assert store.get_scan_state(first)["last_completed_at"] == finished.finished_at.isoformat()


def test_planned_scan_rejects_incomplete_success_and_records_explanation_fallback(radar_db) -> None:
    _, _, store, first, _ = radar_db
    run = store.create_scan_run(
        first, planned_event_count=2, planned_policy_count=1, planned_task_count=2,
    )
    with pytest.raises(ValueError, match="cover all planned tasks"):
        store.finish_scan_run(
            first, run.scan_id, status="completed", scanned_policy_count=1,
            failed_policy_count=0, stats=_scan_stats(scanned_event_count=2),
        )
    assert store.get_scan_run(first, run.scan_id).status == "running"
    observed = _scan_stats(
        scanned_event_count=2, matched_count=1, not_matched_count=1,
        failure_count=1, explanation_fallback_count=1,
        explanation_pending_count=0,
    )
    with pytest.raises(ValueError, match="failed policies"):
        store.finish_scan_run(
            first, run.scan_id, status="completed", scanned_policy_count=1,
            failed_policy_count=1, stats=observed,
        )
    finished = store.finish_scan_run(
        first, run.scan_id, status="partial_failed", scanned_policy_count=1,
        failed_policy_count=1, stats=observed,
    )
    assert finished.matched_count == 1
    assert finished.failure_count == 1
    assert finished.explanation_fallback_count == 1
    assert store.get_scan_state(first)["last_completed_at"] is None


def test_planned_scan_pending_explanation_is_not_fabricated_as_failure(radar_db) -> None:
    _, _, store, first, _ = radar_db
    run = store.create_scan_run(
        first, planned_event_count=1, planned_policy_count=1, planned_task_count=1,
    )
    finished = store.finish_scan_run(
        first, run.scan_id, status="completed", scanned_policy_count=1,
        failed_policy_count=0, stats=_scan_stats(explanation_pending_count=1),
    )
    assert finished.explanation_pending_count == 1
    assert finished.failure_count == 0
    assert finished.token_usage_status == "unavailable"
    assert finished.llm_total_tokens is None


def test_planned_scan_rejects_fake_token_usage_and_wrong_scope(radar_db) -> None:
    _, _, store, first, _ = radar_db
    with pytest.raises(ValueError, match="Planned tasks"):
        store.create_scan_run(
            first, planned_event_count=2, planned_policy_count=2, planned_task_count=1,
        )
    run = store.create_scan_run(
        first, planned_event_count=1, planned_policy_count=1, planned_task_count=1,
    )
    with pytest.raises(ValidationError, match="Unavailable token usage"):
        store.finish_scan_run(
            first, run.scan_id, status="completed", scanned_policy_count=1,
            failed_policy_count=0, stats=_scan_stats(llm_total_tokens=999),
        )
    with pytest.raises(ValueError, match="scope exceeds"):
        store.finish_scan_run(
            first, run.scan_id, status="completed", scanned_policy_count=2,
            failed_policy_count=0, stats=_scan_stats(),
        )
    assert store.get_scan_run(first, run.scan_id).status == "running"


def test_trusted_source_review_changes_only_provenance_and_keeps_mock_isolated(radar_db) -> None:
    _, _, store, _, _ = radar_db
    event, _ = store.import_event(_r5_real_event("r6-reviewed-source"))
    source = event.sources[0]
    original = (event.content, event.allegation_status, str(source.url))
    reviewed = store.review_event_source(
        event.event_id, source.source_id, "source_verified", "human-reviewer",
    )
    assert reviewed.verification_status.value == "source_verified"
    assert reviewed.source_reviewed_by == "human-reviewer"
    assert reviewed.source_reviewed_at is not None
    repeated = store.review_event_source(
        event.event_id, source.source_id, "source_verified", "human-reviewer",
    )
    assert repeated.source_reviewed_at == reviewed.source_reviewed_at
    assert store.get_published_event(event.event_id) is None
    updated = store.get_event(event.event_id)
    assert (updated.content, updated.allegation_status, str(updated.sources[0].url)) == original
    with pytest.raises(ValueError, match="Invalid source"):
        store.review_event_source(event.event_id, source.source_id, "confirmed_fact", "reviewer")
    other, _ = store.import_event(_r5_real_event("r6-other-source"))
    with pytest.raises(RadarAccessError):
        store.review_event_source(event.event_id, other.sources[0].source_id,
                                  "source_verified", "reviewer")
    mock, _ = store.import_event(_event("r6-mock-source"))
    with pytest.raises(RadarAccessError):
        store.review_event_source(mock.event_id, mock.sources[0].source_id,
                                  "source_verified", "reviewer")


def test_legacy_scan_table_migrates_without_changing_existing_run(tmp_path: Path) -> None:
    path = tmp_path / "legacy-scans.sqlite3"
    auth = AuthStore(path)
    _, user = auth.create_mock_session()
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TABLE radar_scan_runs (
                scan_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, status TEXT NOT NULL,
                started_at TEXT NOT NULL, finished_at TEXT, error_message TEXT,
                scanned_policy_count INTEGER NOT NULL DEFAULT 0,
                failed_policy_count INTEGER NOT NULL DEFAULT 0
            )"""
        )
        db.execute(
            """INSERT INTO radar_scan_runs VALUES
                ('legacy-scan',?, 'failed','2026-10-20T00:00:00+00:00',
                 '2026-10-20T00:00:01+00:00','legacy failure',0,1)""",
            (user.id,),
        )
    store = RadarStore(path)
    store.initialize()
    migrated = store.get_scan_run(user.id, "legacy-scan")
    assert migrated is not None
    assert migrated.status == "failed"
    assert migrated.error_message == "legacy failure"
    assert migrated.planned_task_count is None
    assert migrated.token_usage_status == "unavailable"

