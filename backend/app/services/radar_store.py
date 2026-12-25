"""SQLite storage for global Radar events and user-owned Radar results.

Radar shares AuthStore's database and connection/transaction conventions. No
scan, retrieval, LLM, network access, or policy file access happens here.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config import settings
from app.schemas.evidence import EvidencePack
from app.schemas.radar import (
    RadarEventInput,
    RadarEventAnalysis,
    RadarEventRecord,
    RadarEventSourceRecord,
    RadarEventType,
    RadarExplanationContent,
    RadarExplanationRecord,
    RadarMatchEvidenceRecord,
    RadarPolicyMatchRecord,
    RadarPublicationStatus,
    RadarScanRunRecord,
    RadarScanRunStats,
    RadarSourceVerificationStatus,
    RadarUserStateRecord,
)
from app.services.auth_store import AuthStore

_UNSET = object()
_EXPLANATION_PAGE_CLAIM = re.compile(
    r"第\s*[一二三四五六七八九十百千万零〇0-9]+\s*页|\bpages?\s*\d+|\bp(?:age)?\.?\s*\d+",
    re.I,
)
_EXPLANATION_SOURCE_CLAIM = re.compile(
    r"(?:https?://|www\.)|\b[A-Za-z0-9_.-]+\.pdf\b", re.I
)
_EXPLANATION_STRONG_CLAIM = re.compile(
    r"高风险|极高风险|风险等级|必然拒赔|确定拒赔|必然赔付|必赔|"
    r"已确认违法|已确认违规|已经违法|已经违规|构成违法|构成违规|"
    r"监管确认违法|监管确认违规|风险概率\s*(?:为|达|高达)?\s*\d+(?:\.\d+)?%"
)
_EXPLANATION_DIRECT_QUOTE = re.compile(r"[“”「」『』«»\"']")


class RadarConflictError(ValueError):
    """An external ID already exists with different source or event content."""


class RadarAccessError(ValueError):
    """A user, policy, event, or match is absent or inaccessible."""


class RadarMatchBusy(RadarAccessError):
    """A current worker is matching this user, event and policy."""


class RadarMatchStaleError(RadarAccessError):
    """The match claim or event analysis changed before the result was saved."""


class RadarExplanationBusy(RadarAccessError):
    """A current worker is explaining this user, event and policy."""


class RadarExplanationStaleError(RadarAccessError):
    """The explanation claim, R3 match or its evidence is no longer current."""


@dataclass(frozen=True)
class RadarMatchClaim:
    event: RadarEventRecord
    version: str
    token: str | None
    current: RadarPolicyMatchRecord | None


@dataclass(frozen=True)
class RadarExplanationClaim:
    event: RadarEventRecord
    match: RadarPolicyMatchRecord
    evidences: list[RadarMatchEvidenceRecord]
    version: str
    token: str | None
    current: RadarExplanationRecord | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value is not None else None


def _public(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item.pop("input_fingerprint", None)
    item.pop("processing_token", None)
    item.pop("matching_token", None)
    for name in ("is_test_data", "is_primary", "is_read", "is_saved"):
        if name in item:
            item[name] = bool(item[name])
    if "keywords" in item:
        item["keywords"] = json.loads(item.pop("keywords")) if item["keywords"] is not None else None
    if "structured_analysis" in item:
        item["structured_analysis"] = (
            json.loads(item["structured_analysis"])
            if item["structured_analysis"] is not None else None
        )
    for name, empty in (("matched_topics", []), ("query_hits", []), ("retrieval_metadata", {})):
        if name in item:
            item[name] = json.loads(item[name]) if item[name] is not None else empty
    return item


def _match_version(row: sqlite3.Row) -> str | None:
    """Tie R3 results to both original input and the exact R2 analysis."""
    if (
        row["processing_status"] != "completed"
        or not row["structured_analysis"]
        or row["analysis_input_fingerprint"] != row["input_fingerprint"]
    ):
        return None
    material = row["input_fingerprint"] + "\n" + row["structured_analysis"]
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _event_record(db: sqlite3.Connection, row: sqlite3.Row) -> RadarEventRecord:
    sources = db.execute(
        "SELECT * FROM radar_event_sources WHERE event_id=? ORDER BY is_primary DESC,source_id",
        (row["event_id"],),
    ).fetchall()
    return RadarEventRecord.model_validate({
        **_public(row),
        "sources": [_public(source) for source in sources],
    })


def _event_payload(event: RadarEventInput) -> dict[str, Any]:
    """Canonical imported fields, excluding mutable processing/summary data."""
    payload = event.model_dump(mode="json")
    payload["published_at"] = _utc(event.published_at)
    sources = []
    for source in event.sources:
        item = source.model_dump(mode="json")
        item["published_at"] = _utc(source.published_at)
        sources.append(item)
    payload["sources"] = sorted(
        sources,
        key=lambda item: (item["url"], item["name"], item["source_type"]),
    )
    return payload


class RadarStore:
    """Radar tables in the same ``auth.sqlite3`` used by :class:`AuthStore`.

    Pass an explicit temporary path in tests and command-line imports. The
    default path follows the existing DATA_DIR convention.
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        environment: str | None = None,
        auth_store: AuthStore | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else settings.data_dir / "auth.sqlite3"
        self.environment = (environment or settings.app_env).lower()
        self.auth_store = auth_store or AuthStore(self.path)
        if self.auth_store.path != self.path:
            raise ValueError("RadarStore and AuthStore must use the same database")
        self._initialize()

    def _connect(self):
        # Reuse foreign-key, timeout, and transaction behavior already in use
        # for users and policy_owners. AuthStore itself remains unchanged.
        return self.auth_store._connect()

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS radar_events (
                    event_id TEXT PRIMARY KEY,
                    external_id TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    event_type TEXT NOT NULL CHECK(event_type IN
                        ('claim_dispute','regulation','company_notice','court_case',
                         'consumer_complaint','media_report')),
                    insurance_type TEXT,
                    keywords TEXT,
                    allegation_status TEXT CHECK(allegation_status IS NULL OR
                        allegation_status IN ('unconfirmed','confirmed','refuted','not_applicable')),
                    published_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    is_test_data INTEGER NOT NULL CHECK(is_test_data IN (0,1)),
                    processing_status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(processing_status IN ('pending','processing','completed','failed')),
                    input_fingerprint TEXT NOT NULL,
                    structured_analysis TEXT,
                    analysis_input_fingerprint TEXT,
                    processing_error TEXT,
                    processing_attempt_count INTEGER NOT NULL DEFAULT 0,
                    processing_started_at TEXT,
                    processing_finished_at TEXT,
                    processing_token TEXT,
                    publication_status TEXT NOT NULL DEFAULT 'pending_review'
                        CHECK(publication_status IN ('pending_review','published','withdrawn')),
                    reviewed_at TEXT,
                    reviewed_by TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_radar_events_published
                    ON radar_events(is_test_data, published_at DESC);
                CREATE INDEX IF NOT EXISTS idx_radar_events_processing
                    ON radar_events(processing_status, is_test_data, published_at DESC);

                CREATE TABLE IF NOT EXISTS radar_event_sources (
                    source_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL REFERENCES radar_events(event_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    verification_status TEXT NOT NULL CHECK(verification_status IN
                        ('unverified','source_verified','corroborated')),
                    published_at TEXT,
                    is_primary INTEGER NOT NULL CHECK(is_primary IN (0,1)),
                    source_reviewed_at TEXT,
                    source_reviewed_by TEXT,
                    UNIQUE(event_id, url)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_sources_event
                    ON radar_event_sources(event_id);

                CREATE TABLE IF NOT EXISTS radar_policy_matches (
                    match_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    policy_id TEXT NOT NULL REFERENCES policy_owners(policy_id) ON DELETE CASCADE,
                    event_id TEXT NOT NULL REFERENCES radar_events(event_id) ON DELETE CASCADE,
                    match_status TEXT NOT NULL CHECK(match_status IN
                        ('matched','not_matched','insufficient_evidence')),
                    relevance_score REAL CHECK(relevance_score IS NULL OR
                        (relevance_score >= 0 AND relevance_score <= 1)),
                    relevance_level TEXT,
                    match_reason TEXT,
                    event_input_fingerprint TEXT,
                    match_version TEXT,
                    matching_token TEXT,
                    matching_started_at TEXT,
                    matched_topics TEXT,
                    query_hits TEXT,
                    retrieval_metadata TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, policy_id, event_id)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_matches_user_event
                    ON radar_policy_matches(user_id, event_id);
                CREATE INDEX IF NOT EXISTS idx_radar_matches_policy
                    ON radar_policy_matches(policy_id);

                CREATE TABLE IF NOT EXISTS radar_match_evidences (
                    evidence_id TEXT PRIMARY KEY,
                    match_id TEXT NOT NULL REFERENCES radar_policy_matches(match_id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL,
                    page_start INTEGER NOT NULL CHECK(page_start >= 1),
                    page_end INTEGER NOT NULL CHECK(page_end >= page_start),
                    section_title TEXT,
                    excerpt TEXT NOT NULL,
                    match_reason TEXT,
                    UNIQUE(match_id, chunk_id)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_evidences_match
                    ON radar_match_evidences(match_id);

                CREATE TABLE IF NOT EXISTS radar_match_explanations (
                    explanation_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    policy_id TEXT NOT NULL REFERENCES policy_owners(policy_id) ON DELETE CASCADE,
                    event_id TEXT NOT NULL REFERENCES radar_events(event_id) ON DELETE CASCADE,
                    match_id TEXT NOT NULL REFERENCES radar_policy_matches(match_id) ON DELETE CASCADE,
                    match_version TEXT NOT NULL,
                    evidence_fingerprint TEXT NOT NULL,
                    explanation_version TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('processing','completed','failed')),
                    processing_token TEXT,
                    processing_started_at TEXT,
                    completed_at TEXT,
                    error_code TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
                    content TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, policy_id, event_id)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_explanations_match
                    ON radar_match_explanations(match_id);

                CREATE TABLE IF NOT EXISTS radar_user_states (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    event_id TEXT NOT NULL REFERENCES radar_events(event_id) ON DELETE CASCADE,
                    is_read INTEGER NOT NULL DEFAULT 0 CHECK(is_read IN (0,1)),
                    is_saved INTEGER NOT NULL DEFAULT 0 CHECK(is_saved IN (0,1)),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(user_id, event_id)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_states_saved
                    ON radar_user_states(user_id, is_saved);

                CREATE TABLE IF NOT EXISTS radar_scan_runs (
                    scan_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    status TEXT NOT NULL CHECK(status IN
                        ('running','completed','partial_failed','failed')),
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_message TEXT,
                    scanned_policy_count INTEGER NOT NULL DEFAULT 0 CHECK(scanned_policy_count >= 0),
                    failed_policy_count INTEGER NOT NULL DEFAULT 0 CHECK(failed_policy_count >= 0),
                    planned_event_count INTEGER CHECK(planned_event_count IS NULL OR planned_event_count >= 0),
                    planned_policy_count INTEGER CHECK(planned_policy_count IS NULL OR planned_policy_count >= 0),
                    planned_task_count INTEGER CHECK(planned_task_count IS NULL OR planned_task_count >= 0),
                    scanned_event_count INTEGER NOT NULL DEFAULT 0 CHECK(scanned_event_count >= 0),
                    matched_count INTEGER NOT NULL DEFAULT 0 CHECK(matched_count >= 0),
                    not_matched_count INTEGER NOT NULL DEFAULT 0 CHECK(not_matched_count >= 0),
                    insufficient_evidence_count INTEGER NOT NULL DEFAULT 0 CHECK(insufficient_evidence_count >= 0),
                    failure_count INTEGER NOT NULL DEFAULT 0 CHECK(failure_count >= 0),
                    explanation_fallback_count INTEGER NOT NULL DEFAULT 0 CHECK(explanation_fallback_count >= 0),
                    explanation_pending_count INTEGER NOT NULL DEFAULT 0 CHECK(explanation_pending_count >= 0),
                    duration_ms INTEGER CHECK(duration_ms IS NULL OR duration_ms >= 0),
                    llm_request_count INTEGER NOT NULL DEFAULT 0 CHECK(llm_request_count >= 0),
                    token_usage_status TEXT NOT NULL DEFAULT 'unavailable'
                        CHECK(token_usage_status IN ('available','unavailable')),
                    llm_prompt_tokens INTEGER CHECK(llm_prompt_tokens IS NULL OR llm_prompt_tokens >= 0),
                    llm_completion_tokens INTEGER CHECK(llm_completion_tokens IS NULL OR llm_completion_tokens >= 0),
                    llm_total_tokens INTEGER CHECK(llm_total_tokens IS NULL OR llm_total_tokens >= 0)
                );
                CREATE INDEX IF NOT EXISTS idx_radar_scan_user_started
                    ON radar_scan_runs(user_id, started_at DESC);
                CREATE INDEX IF NOT EXISTS idx_radar_scan_completed
                    ON radar_scan_runs(user_id, finished_at DESC) WHERE status='completed';
                COMMIT;
                """
            )
            # R1 databases already have radar_events. Add only missing R2
            # columns in place; never rebuild a table or rewrite event rows.
            db.execute("BEGIN IMMEDIATE")
            existing = {
                row[1] for row in db.execute("PRAGMA table_info(radar_events)")
            }
            additions = {
                "structured_analysis": "TEXT",
                "analysis_input_fingerprint": "TEXT",
                "processing_error": "TEXT",
                "processing_attempt_count": "INTEGER NOT NULL DEFAULT 0",
                "processing_started_at": "TEXT",
                "processing_finished_at": "TEXT",
                "processing_token": "TEXT",
                "publication_status": "TEXT NOT NULL DEFAULT 'pending_review'",
                "reviewed_at": "TEXT",
                "reviewed_by": "TEXT",
            }
            for name, definition in additions.items():
                if name not in existing:
                    db.execute(f"ALTER TABLE radar_events ADD COLUMN {name} {definition}")
            source_columns = {
                row[1] for row in db.execute("PRAGMA table_info(radar_event_sources)")
            }
            for name in ("source_reviewed_at", "source_reviewed_by"):
                if name not in source_columns:
                    db.execute(f"ALTER TABLE radar_event_sources ADD COLUMN {name} TEXT")
            db.execute(
                """CREATE INDEX IF NOT EXISTS idx_radar_events_publication
                   ON radar_events(publication_status,is_test_data,published_at DESC,event_id DESC)"""
            )
            # Existing R1/R2 match rows retain their original meaning. R3
            # results carry a version and are read through dedicated methods.
            match_columns = {
                row[1] for row in db.execute("PRAGMA table_info(radar_policy_matches)")
            }
            match_additions = {
                "event_input_fingerprint": "TEXT",
                "match_version": "TEXT",
                "matching_token": "TEXT",
                "matching_started_at": "TEXT",
                "matched_topics": "TEXT",
                "query_hits": "TEXT",
                "retrieval_metadata": "TEXT",
            }
            for name, definition in match_additions.items():
                if name not in match_columns:
                    db.execute(f"ALTER TABLE radar_policy_matches ADD COLUMN {name} {definition}")
            scan_columns = {
                row[1] for row in db.execute("PRAGMA table_info(radar_scan_runs)")
            }
            scan_additions = {
                "planned_event_count": "INTEGER",
                "planned_policy_count": "INTEGER",
                "planned_task_count": "INTEGER",
                "scanned_event_count": "INTEGER NOT NULL DEFAULT 0",
                "matched_count": "INTEGER NOT NULL DEFAULT 0",
                "not_matched_count": "INTEGER NOT NULL DEFAULT 0",
                "insufficient_evidence_count": "INTEGER NOT NULL DEFAULT 0",
                "failure_count": "INTEGER NOT NULL DEFAULT 0",
                "explanation_fallback_count": "INTEGER NOT NULL DEFAULT 0",
                "explanation_pending_count": "INTEGER NOT NULL DEFAULT 0",
                "duration_ms": "INTEGER",
                "llm_request_count": "INTEGER NOT NULL DEFAULT 0",
                "token_usage_status": "TEXT NOT NULL DEFAULT 'unavailable'",
                "llm_prompt_tokens": "INTEGER",
                "llm_completion_tokens": "INTEGER",
                "llm_total_tokens": "INTEGER",
            }
            for name, definition in scan_additions.items():
                if name not in scan_columns:
                    db.execute(f"ALTER TABLE radar_scan_runs ADD COLUMN {name} {definition}")

    def initialize(self) -> None:
        """Safely reapply Radar table creation without touching existing rows."""
        self._initialize()

    @staticmethod
    def _require_user(db: sqlite3.Connection, user_id: str) -> None:
        if db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
            raise RadarAccessError("User does not exist")

    @staticmethod
    def _require_owner(db: sqlite3.Connection, user_id: str, policy_id: str) -> None:
        if db.execute(
            "SELECT 1 FROM policy_owners WHERE policy_id=? AND user_id=?",
            (policy_id, user_id),
        ).fetchone() is None:
            raise RadarAccessError("Policy is not owned by user")

    @staticmethod
    def _require_event(db: sqlite3.Connection, event_id: str, *, include_test_data: bool) -> None:
        if db.execute(
            "SELECT 1 FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
            (event_id, int(include_test_data)),
        ).fetchone() is None:
            raise RadarAccessError("Event does not exist or is test data")

    def _visible(self, include_test_data: bool) -> bool:
        # Production cannot opt in to Mock even if a database was copied from dev.
        return include_test_data and self.environment == "development"

    def import_event(self, event: RadarEventInput) -> tuple[RadarEventRecord, bool]:
        """Insert an event and all its sources atomically; repeat is a no-op.

        Ordinary imports cannot claim source verification. That status must be
        established through a future trusted review process, never an LLM.
        """
        event = RadarEventInput.model_validate(event.model_dump(mode="python"))
        if event.is_test_data and self.environment != "development":
            raise ValueError("Test events are forbidden outside development")
        if event.is_test_data and self.path.resolve() == (settings.data_dir / "auth.sqlite3").resolve():
            raise ValueError("Test events require an isolated database")
        if any(source.verification_status != "unverified" for source in event.sources):
            raise ValueError("Source verification requires a separate trusted review")
        if event.event_type in {"claim_dispute", "consumer_complaint"} and event.allegation_status != "unconfirmed":
            raise ValueError("Disputes and complaints remain unconfirmed during ordinary import")
        payload = _event_payload(event)
        fingerprint = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        now = _now()
        event_id = str(uuid.uuid4())
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM radar_events WHERE external_id=?", (event.external_id,)
            ).fetchone()
            if existing is not None:
                if existing["input_fingerprint"] != fingerprint:
                    raise RadarConflictError(f"Conflicting external_id: {event.external_id}")
                return _event_record(db, existing), False
            db.execute(
                """INSERT INTO radar_events
                   (event_id,external_id,title,content,summary,event_type,insurance_type,
                    keywords,allegation_status,published_at,created_at,updated_at,
                    is_test_data,processing_status,input_fingerprint)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    event_id, event.external_id, event.title, event.content, None,
                    event.event_type.value, event.insurance_type,
                    json.dumps(event.keywords, ensure_ascii=False) if event.keywords is not None else None,
                    event.allegation_status.value if event.allegation_status is not None else None,
                    _utc(event.published_at), now, now, int(event.is_test_data), "pending", fingerprint,
                ),
            )
            for source in event.sources:
                db.execute(
                    """INSERT INTO radar_event_sources
                       (source_id,event_id,name,url,source_type,verification_status,published_at,is_primary)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid.uuid4()), event_id, source.name, str(source.url),
                        source.source_type, source.verification_status.value,
                        _utc(source.published_at), int(source.is_primary),
                    ),
                )
            stored = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, stored), True

    def get_event(self, event_id: str, *, include_test_data: bool = False) -> RadarEventRecord | None:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
                (event_id, int(self._visible(include_test_data))),
            ).fetchone()
            return _event_record(db, row) if row else None

    @staticmethod
    def _published_event_sql(event_alias: str = "radar_events") -> str:
        """Visible events retain current analysis and audited source provenance."""
        if event_alias not in {"radar_events", "e"}:
            raise ValueError("Invalid event table alias")
        prefix = f"{event_alias}."
        return (
            f"{prefix}is_test_data=0 AND {prefix}publication_status='published' "
            f"AND {prefix}processing_status='completed' "
            f"AND {prefix}structured_analysis IS NOT NULL "
            f"AND {prefix}analysis_input_fingerprint={prefix}input_fingerprint "
            "AND EXISTS (SELECT 1 FROM radar_event_sources src "
            f"WHERE src.event_id={prefix}event_id) "
            "AND NOT EXISTS (SELECT 1 FROM radar_event_sources src "
            f"WHERE src.event_id={prefix}event_id AND ("
            "src.verification_status='unverified' OR src.source_reviewed_at IS NULL "
            "OR src.source_reviewed_by IS NULL OR src.source_reviewed_by=''))"
        )

    def publish_event(self, event_id: str, reviewed_by: str) -> RadarEventRecord:
        """Trusted internal review action; never called by ordinary import or R2.

        This method does not verify source facts or allegations. ``reviewed_by``
        is an audit identifier supplied by a trusted administrative workflow;
        no public Radar route should expose this operation.
        """
        if not isinstance(reviewed_by, str) or not reviewed_by.strip():
            raise ValueError("reviewed_by is required")
        reviewed_by = reviewed_by.strip()
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            if row is None or row["is_test_data"]:
                raise RadarAccessError("Event is unavailable for publication")
            if _match_version(row) is None:
                raise RadarAccessError("Event has no current completed analysis")
            sources = db.execute(
                """SELECT verification_status,source_reviewed_at,source_reviewed_by
                   FROM radar_event_sources WHERE event_id=?""",
                (event_id,),
            ).fetchall()
            if not sources or any(
                source["verification_status"] == RadarSourceVerificationStatus.UNVERIFIED.value
                or not source["source_reviewed_at"]
                or not source["source_reviewed_by"]
                for source in sources
            ):
                raise RadarAccessError("Event sources require recorded manual review")
            if row["publication_status"] != RadarPublicationStatus.PUBLISHED.value:
                now = _now()
                db.execute(
                    """UPDATE radar_events SET publication_status='published',
                       reviewed_at=?,reviewed_by=?,updated_at=? WHERE event_id=?""",
                    (now, reviewed_by, now, event_id),
                )
                row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, row)

    def review_event_source(
        self,
        event_id: str,
        source_id: str,
        status: str | RadarSourceVerificationStatus,
        reviewed_by: str,
    ) -> RadarEventSourceRecord:
        """Record a trusted provenance check without changing event facts.

        This administrative operation only changes a source's verification
        status and review audit. Publication remains a separate explicit step.
        """
        if not isinstance(reviewed_by, str) or not reviewed_by.strip():
            raise ValueError("reviewed_by is required")
        try:
            verification = RadarSourceVerificationStatus(status).value
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid source verification status") from exc
        reviewed_by = reviewed_by.strip()
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT s.* FROM radar_event_sources s
                   JOIN radar_events e ON e.event_id=s.event_id
                   WHERE s.event_id=? AND s.source_id=? AND e.is_test_data=0""",
                (event_id, source_id),
            ).fetchone()
            if row is None:
                raise RadarAccessError("Source is unavailable for review")
            if (
                row["verification_status"] != verification
                or row["source_reviewed_by"] != reviewed_by
                or row["source_reviewed_at"] is None
            ):
                db.execute(
                    """UPDATE radar_event_sources SET verification_status=?,
                       source_reviewed_at=?,source_reviewed_by=? WHERE source_id=?""",
                    (verification, _now(), reviewed_by, source_id),
                )
                row = db.execute(
                    "SELECT * FROM radar_event_sources WHERE source_id=?", (source_id,)
                ).fetchone()
            return RadarEventSourceRecord.model_validate(_public(row))

    def unpublish_event(self, event_id: str, reviewed_by: str) -> RadarEventRecord:
        """Withdraw a real event from all public reads, retaining review audit."""
        if not isinstance(reviewed_by, str) or not reviewed_by.strip():
            raise ValueError("reviewed_by is required")
        reviewed_by = reviewed_by.strip()
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            if row is None or row["is_test_data"]:
                raise RadarAccessError("Event is unavailable for publication")
            if row["publication_status"] != RadarPublicationStatus.WITHDRAWN.value:
                now = _now()
                db.execute(
                    """UPDATE radar_events SET publication_status='withdrawn',
                       reviewed_at=?,reviewed_by=?,updated_at=? WHERE event_id=?""",
                    (now, reviewed_by, now, event_id),
                )
                row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, row)

    def get_published_event(self, event_id: str) -> RadarEventRecord | None:
        """Read only events approved for the production industry feed."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                f"SELECT * FROM radar_events WHERE event_id=? AND {self._published_event_sql()}",
                (event_id,),
            ).fetchone()
            return _event_record(db, row) if row else None

    def list_published_events(
        self,
        *,
        event_type: str | None = None,
        before: tuple[datetime | str, str] | None = None,
        limit: int = 100,
    ) -> list[RadarEventRecord]:
        """Stable descending keyset pagination over human-approved real events."""
        if event_type is not None and event_type not in {kind.value for kind in RadarEventType}:
            raise ValueError("Invalid event type")
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination limit")
        before_time: str | None = None
        before_id: str | None = None
        if before is not None:
            if not isinstance(before, tuple) or len(before) != 2 or not isinstance(before[1], str) or not before[1]:
                raise ValueError("Invalid pagination cursor")
            try:
                timestamp = (datetime.fromisoformat(before[0].replace("Z", "+00:00"))
                             if isinstance(before[0], str) else before[0])
            except ValueError as exc:
                raise ValueError("Invalid pagination cursor") from exc
            if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError("Invalid pagination cursor")
            before_time = _utc(timestamp)
            before_id = before[1]
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                f"""SELECT * FROM radar_events WHERE {self._published_event_sql()}
                    AND (? IS NULL OR event_type=?)
                    AND (? IS NULL OR published_at<? OR (published_at=? AND event_id<?))
                    ORDER BY published_at DESC,event_id DESC LIMIT ?""",
                (event_type, event_type, before_time, before_time, before_time, before_id, limit),
            ).fetchall()
            return [_event_record(db, row) for row in rows]

    def get_published_user_state(self, user_id: str, event_id: str) -> RadarUserStateRecord | None:
        """Return one user's state only while the event is publicly visible."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            self._require_user(db, user_id)
            row = db.execute(
                f"""SELECT s.* FROM radar_user_states s
                    JOIN radar_events e ON e.event_id=s.event_id
                    WHERE s.user_id=? AND s.event_id=? AND {self._published_event_sql('e')}""",
                (user_id, event_id),
            ).fetchone()
            return RadarUserStateRecord.model_validate(_public(row)) if row else None

    def set_published_user_state(
        self,
        user_id: str,
        event_id: str,
        *,
        is_read: bool | None = None,
        is_saved: bool | None = None,
    ) -> RadarUserStateRecord:
        """Patch independent fields without changing timestamps on repeat calls."""
        if is_read is None and is_saved is None:
            raise ValueError("At least one state change is required")
        if is_read is not None and type(is_read) is not bool:
            raise ValueError("is_read must be bool")
        if is_saved is not None and type(is_saved) is not bool:
            raise ValueError("is_saved must be bool")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            visible = db.execute(
                f"SELECT 1 FROM radar_events WHERE event_id=? AND {self._published_event_sql()}",
                (event_id,),
            ).fetchone()
            if visible is None:
                raise RadarAccessError("Event is not published")
            old = db.execute(
                "SELECT * FROM radar_user_states WHERE user_id=? AND event_id=?",
                (user_id, event_id),
            ).fetchone()
            read = int(is_read) if is_read is not None else (old["is_read"] if old else 0)
            saved = int(is_saved) if is_saved is not None else (old["is_saved"] if old else 0)
            if old is not None and old["is_read"] == read and old["is_saved"] == saved:
                return RadarUserStateRecord.model_validate(_public(old))
            db.execute(
                """INSERT INTO radar_user_states(user_id,event_id,is_read,is_saved,updated_at)
                   VALUES (?,?,?,?,?) ON CONFLICT(user_id,event_id) DO UPDATE SET
                   is_read=excluded.is_read,is_saved=excluded.is_saved,updated_at=excluded.updated_at""",
                (user_id, event_id, read, saved, _now()),
            )
            row = db.execute(
                "SELECT * FROM radar_user_states WHERE user_id=? AND event_id=?",
                (user_id, event_id),
            ).fetchone()
            return RadarUserStateRecord.model_validate(_public(row))

    def get_event_by_external_id(
        self, external_id: str, *, include_test_data: bool = False
    ) -> RadarEventRecord | None:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM radar_events WHERE external_id=? AND (is_test_data=0 OR ?)",
                (external_id, int(self._visible(include_test_data))),
            ).fetchone()
            return _event_record(db, row) if row else None

    def list_events(
        self,
        *,
        processing_status: str | None = None,
        include_test_data: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> list[RadarEventRecord]:
        """List global events, including R2's pending-event queue."""
        if processing_status is not None and processing_status not in {
            "pending", "processing", "completed", "failed"
        }:
            raise ValueError("Invalid processing status")
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Invalid pagination")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT * FROM radar_events
                   WHERE (? IS NULL OR processing_status=?) AND (is_test_data=0 OR ?)
                   ORDER BY published_at DESC,event_id LIMIT ? OFFSET ?""",
                (processing_status,processing_status,int(self._visible(include_test_data)),limit,offset),
            ).fetchall()
            return [_event_record(db, row) for row in rows]

    def get_sources(
        self, event_id: str, *, include_test_data: bool = False
    ) -> list[RadarEventSourceRecord]:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT s.* FROM radar_event_sources s JOIN radar_events e ON e.event_id=s.event_id
                   WHERE s.event_id=? AND (e.is_test_data=0 OR ?) ORDER BY s.is_primary DESC,s.source_id""",
                (event_id, int(self._visible(include_test_data))),
            ).fetchall()
            return [RadarEventSourceRecord.model_validate(_public(row)) for row in rows]

    def update_event_processing(
        self,
        event_id: str,
        *,
        status: str,
        summary: str | None | object = _UNSET,
        insurance_type: str | None | object = _UNSET,
        keywords: list[str] | None | object = _UNSET,
    ) -> RadarEventRecord:
        """Persist R2 enrichment without changing event text or verification."""
        if status not in {"pending", "processing", "completed", "failed"}:
            raise ValueError("Invalid processing status")
        if insurance_type is not _UNSET and insurance_type is not None and not isinstance(insurance_type, str):
            raise ValueError("insurance_type must be text or None")
        if keywords is not _UNSET and keywords is not None and (
            not isinstance(keywords, list) or any(not isinstance(item, str) for item in keywords)
        ):
            raise ValueError("keywords must be a list of text or None")
        if summary is not _UNSET and summary is not None and not isinstance(summary, str):
            raise ValueError("summary must be text or None")
        assignments = ["processing_status=?", "updated_at=?"]
        values: list[Any] = [status, _now()]
        if summary is not _UNSET:
            assignments.append("summary=?")
            values.append(summary)
        if insurance_type is not _UNSET:
            assignments.append("insurance_type=?")
            values.append(insurance_type)
        if keywords is not _UNSET:
            assignments.append("keywords=?")
            values.append(json.dumps(keywords, ensure_ascii=False) if keywords is not None else None)
        values.append(event_id)
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                f"UPDATE radar_events SET {','.join(assignments)} WHERE event_id=?",
                values,
            )
            row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            if row is None:
                raise RadarAccessError("Event does not exist")
            return _event_record(db, row)

    def claim_event_for_processing(
        self,
        event_id: str,
        *,
        include_test_data: bool = False,
        stale_after_seconds: int = 600,
    ) -> tuple[RadarEventRecord, str | None]:
        """Atomically claim one event, or return no token if already handled.

        A claim token stops a late worker from overwriting a newer retry. A
        crashed worker may be reclaimed after the bounded stale interval.
        """
        if stale_after_seconds < 1:
            raise ValueError("stale_after_seconds must be positive")
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
                (event_id, int(self._visible(include_test_data))),
            ).fetchone()
            if row is None:
                raise RadarAccessError("Event does not exist or is test data")
            if (
                row["processing_status"] == "completed"
                and row["structured_analysis"] is not None
                and row["analysis_input_fingerprint"] == row["input_fingerprint"]
            ):
                return _event_record(db, row), None
            if row["processing_status"] == "processing" and row["processing_started_at"]:
                try:
                    started = datetime.fromisoformat(row["processing_started_at"])
                    fresh = now - started < timedelta(seconds=stale_after_seconds)
                except (ValueError, TypeError):
                    fresh = False
                if fresh:
                    return _event_record(db, row), None
            token = str(uuid.uuid4())
            db.execute(
                """UPDATE radar_events SET processing_status='processing',
                   processing_error=NULL,processing_started_at=?,processing_finished_at=NULL,
                   processing_token=?,processing_attempt_count=processing_attempt_count+1,
                   updated_at=? WHERE event_id=?""",
                (now.isoformat(),token,now.isoformat(),event_id),
            )
            claimed = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, claimed), token

    def complete_event_processing(
        self,
        event_id: str,
        token: str,
        analysis: RadarEventAnalysis,
    ) -> RadarEventRecord:
        """Commit a validated analysis only for the current processing claim."""
        if not isinstance(analysis, RadarEventAnalysis):
            raise TypeError("analysis must be RadarEventAnalysis")
        analysis = RadarEventAnalysis.model_validate(analysis.model_dump(mode="python"))
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=?", (event_id,)
            ).fetchone()
            if row is None or row["processing_status"] != "processing" or row["processing_token"] != token:
                raise RadarAccessError("Processing claim is no longer current")
            if row["event_type"] in {"claim_dispute", "consumer_complaint"} and (
                analysis.information_basis not in {"consumer_allegation", "unconfirmed", "unknown"}
            ):
                raise ValueError("Unconfirmed dispute cannot become a formal finding")
            insurance_type = row["insurance_type"] or (
                analysis.insurance_type.value if analysis.insurance_type is not None else None
            )
            keywords = row["keywords"]
            if not keywords or json.loads(keywords) == []:
                keywords = json.dumps(analysis.keywords, ensure_ascii=False)
            now = _now()
            db.execute(
                """UPDATE radar_events SET processing_status='completed',
                   structured_analysis=?,analysis_input_fingerprint=input_fingerprint,
                   summary=?,insurance_type=?,keywords=?,processing_error=NULL,
                   processing_finished_at=?,processing_token=NULL,updated_at=?
                   WHERE event_id=? AND processing_token=?""",
                (
                    json.dumps(analysis.model_dump(mode="json"), ensure_ascii=False, sort_keys=True),
                    analysis.summary,insurance_type,keywords,now,now,event_id,token,
                ),
            )
            completed = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, completed)

    def fail_event_processing(self, event_id: str, token: str, error_code: str) -> RadarEventRecord:
        """Record only a bounded error category, never raw prompts or API errors."""
        allowed = {
            "timeout", "network", "api_error", "invalid_json", "invalid_schema",
            "invalid_analysis", "unexpected",
        }
        if error_code not in allowed:
            raise ValueError("Invalid processing error category")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE radar_events SET processing_status='failed',processing_error=?,
                   processing_finished_at=?,processing_token=NULL,updated_at=?
                   WHERE event_id=? AND processing_status='processing' AND processing_token=?""",
                (error_code,_now(),_now(),event_id,token),
            )
            if db.execute("SELECT changes()").fetchone()[0] != 1:
                raise RadarAccessError("Processing claim is no longer current")
            row = db.execute("SELECT * FROM radar_events WHERE event_id=?", (event_id,)).fetchone()
            return _event_record(db, row)

    @staticmethod
    def _current_match_row(
        db: sqlite3.Connection,
        user_id: str,
        policy_id: str,
        event_id: str,
        event_row: sqlite3.Row,
    ) -> sqlite3.Row | None:
        """Return a completed R3 decision only for the current R2 analysis."""
        version = _match_version(event_row)
        if version is None:
            return None
        row = db.execute(
            """SELECT m.* FROM radar_policy_matches m
               JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
               WHERE m.user_id=? AND m.policy_id=? AND m.event_id=?""",
            (user_id, policy_id, event_id),
        ).fetchone()
        if (
            row is None
            or row["matching_token"] is not None
            or row["match_version"] != version
            or row["event_input_fingerprint"] != event_row["input_fingerprint"]
        ):
            return None
        if row["match_status"] in {"matched", "not_matched"}:
            count = db.execute(
                "SELECT COUNT(*) FROM radar_match_evidences WHERE match_id=?",
                (row["match_id"],),
            ).fetchone()[0]
            if count == 0:
                return None
        return row

    @staticmethod
    def _visible_legacy_or_current_match(
        db: sqlite3.Connection,
        match_row: sqlite3.Row,
        event_row: sqlite3.Row,
    ) -> bool:
        """Keep R1 rows readable while suppressing stale/in-flight R3 rows."""
        if match_row["matching_token"] is not None:
            return False
        if match_row["match_version"] is None:
            return True
        if (
            match_row["match_version"] != _match_version(event_row)
            or match_row["event_input_fingerprint"] != event_row["input_fingerprint"]
        ):
            return False
        if match_row["match_status"] in {"matched", "not_matched"}:
            return db.execute(
                "SELECT 1 FROM radar_match_evidences WHERE match_id=? LIMIT 1",
                (match_row["match_id"],),
            ).fetchone() is not None
        return True

    def _has_visible_matched_policy(
        self,
        db: sqlite3.Connection,
        user_id: str,
        event_row: sqlite3.Row,
    ) -> bool:
        rows = db.execute(
            """SELECT m.* FROM radar_policy_matches m
               JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
               WHERE m.user_id=? AND m.event_id=? AND m.match_status='matched'""",
            (user_id, event_row["event_id"]),
        ).fetchall()
        return any(
            self._visible_legacy_or_current_match(db, row, event_row)
            for row in rows
        )

    def claim_policy_match(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
        stale_after_seconds: int = 600,
    ) -> RadarMatchClaim:
        """Claim one policy decision without trusting caller-supplied ownership.

        Successful current decisions are reused. An unavailable previous result
        can be retried; a newer claim replaces an old claim after the timeout or
        immediately when the event analysis changes.
        """
        if stale_after_seconds < 1:
            raise ValueError("stale_after_seconds must be positive")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_owner(db, user_id, policy_id)
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
                (event_id, int(self._visible(include_test_data))),
            ).fetchone()
            if event_row is None:
                raise RadarAccessError("Event does not exist or is test data")
            version = _match_version(event_row)
            if version is None:
                raise RadarAccessError("Event has no current structured analysis")
            existing = db.execute(
                """SELECT * FROM radar_policy_matches
                   WHERE user_id=? AND policy_id=? AND event_id=?""",
                (user_id, policy_id, event_id),
            ).fetchone()
            if existing is not None:
                if existing["matching_token"] is not None and existing["match_version"] == version:
                    try:
                        started = datetime.fromisoformat(existing["matching_started_at"])
                        fresh = datetime.now(timezone.utc) - started < timedelta(
                            seconds=stale_after_seconds
                        )
                    except (TypeError, ValueError):
                        fresh = False
                    if fresh:
                        raise RadarMatchBusy("Policy match is already being processed")
                elif existing["matching_token"] is None:
                    current = self._current_match_row(
                        db, user_id, policy_id, event_id, event_row
                    )
                    if current is not None and current["match_status"] in {
                        "matched", "not_matched"
                    }:
                        return RadarMatchClaim(
                            _event_record(db, event_row),
                            version,
                            None,
                            RadarPolicyMatchRecord.model_validate(_public(current)),
                        )
            token = str(uuid.uuid4())
            now = _now()
            if existing is None:
                db.execute(
                    """INSERT INTO radar_policy_matches
                       (match_id,user_id,policy_id,event_id,match_status,relevance_score,
                        relevance_level,match_reason,event_input_fingerprint,match_version,
                        matching_token,matching_started_at,matched_topics,query_hits,
                        retrieval_metadata,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user_id, policy_id, event_id,
                     "insufficient_evidence", None, None, None,
                     event_row["input_fingerprint"], version, token, now,
                     "[]", "[]", "{}", now, now),
                )
            else:
                db.execute(
                    """UPDATE radar_policy_matches SET event_input_fingerprint=?,
                       match_version=?,matching_token=?,matching_started_at=?,updated_at=?
                       WHERE match_id=?""",
                    (event_row["input_fingerprint"], version, token, now, now,
                     existing["match_id"]),
                )
            return RadarMatchClaim(_event_record(db, event_row), version, token, None)

    def commit_policy_match(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        token: str,
        version: str,
        status: str,
        *,
        evidence_pack: EvidencePack | None,
        matched_topics: list[str],
        match_reason: str,
        relevance_level: str | None,
        query_hits: list[dict[str, Any]],
        retrieval_metadata: dict[str, Any],
        match_reasons: dict[str, str],
        section_titles: dict[str, str],
        include_test_data: bool = False,
    ) -> RadarPolicyMatchRecord:
        """Atomically replace a current match decision and all its evidence."""
        if status not in {"matched", "not_matched", "insufficient_evidence"}:
            raise ValueError("Invalid match status")
        if not token or not version:
            raise ValueError("A match claim token and version are required")
        if not isinstance(match_reason, str) or not match_reason.strip():
            raise ValueError("match_reason must be nonempty")
        if relevance_level is not None and not isinstance(relevance_level, str):
            raise ValueError("relevance_level must be text or None")
        if (
            not isinstance(matched_topics, list)
            or len(matched_topics) > 20
            or any(not isinstance(topic, str) or not topic.strip() for topic in matched_topics)
            or len(matched_topics) != len(set(matched_topics))
        ):
            raise ValueError("matched_topics must be a unique text list")
        if not isinstance(query_hits, list) or any(not isinstance(hit, dict) for hit in query_hits):
            raise ValueError("query_hits must be a list of objects")
        if not isinstance(retrieval_metadata, dict):
            raise ValueError("retrieval_metadata must be an object")
        if not isinstance(match_reasons, dict) or not isinstance(section_titles, dict):
            raise ValueError("Evidence annotations must be mappings")
        if any(
            not isinstance(chunk_id, str) or not isinstance(reason, str)
            for chunk_id, reason in match_reasons.items()
        ) or any(
            not isinstance(chunk_id, str) or not isinstance(title, str)
            for chunk_id, title in section_titles.items()
        ):
            raise ValueError("Evidence annotations must contain text keys and values")
        topics_json = json.dumps(matched_topics, ensure_ascii=False, allow_nan=False)
        hits_json = json.dumps(query_hits, ensure_ascii=False, allow_nan=False)
        metadata_json = json.dumps(retrieval_metadata, ensure_ascii=False, allow_nan=False)
        if evidence_pack is not None and not isinstance(evidence_pack, EvidencePack):
            raise TypeError("evidence_pack must be an EvidencePack")
        items = evidence_pack.evidences if evidence_pack is not None else []
        if evidence_pack is not None and evidence_pack.policy_id != policy_id:
            raise ValueError("EvidencePack policy_id differs from match policy_id")
        if status in {"matched", "not_matched"} and not items:
            raise ValueError("A definitive match decision requires contract evidence")
        seen: set[str] = set()
        for item in items:
            if (
                item.policy_id != policy_id
                or not item.chunk_id.strip()
                or item.page_start < 1
                or item.page_end < item.page_start
                or not item.text.strip()
                or item.chunk_id in seen
            ):
                raise ValueError("Invalid or duplicate EvidenceItem provenance")
            seen.add(item.chunk_id)
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_owner(db, user_id, policy_id)
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
                (event_id, int(self._visible(include_test_data))),
            ).fetchone()
            if event_row is None or _match_version(event_row) != version:
                raise RadarMatchStaleError("Event analysis changed before matching completed")
            row = db.execute(
                """SELECT * FROM radar_policy_matches
                   WHERE user_id=? AND policy_id=? AND event_id=?""",
                (user_id, policy_id, event_id),
            ).fetchone()
            if (
                row is None
                or row["matching_token"] != token
                or row["match_version"] != version
                or row["event_input_fingerprint"] != event_row["input_fingerprint"]
            ):
                raise RadarMatchStaleError("Match claim is no longer current")
            db.execute(
                """UPDATE radar_policy_matches SET match_status=?,relevance_score=NULL,
                   relevance_level=?,match_reason=?,matching_token=NULL,
                   matching_started_at=NULL,matched_topics=?,query_hits=?,
                   retrieval_metadata=?,updated_at=? WHERE match_id=? AND matching_token=?""",
                (status, relevance_level, match_reason.strip(), topics_json, hits_json,
                 metadata_json, _now(), row["match_id"], token),
            )
            if db.execute("SELECT changes()").fetchone()[0] != 1:
                raise RadarMatchStaleError("Match claim is no longer current")
            db.execute("DELETE FROM radar_match_evidences WHERE match_id=?", (row["match_id"],))
            for item in items:
                db.execute(
                    """INSERT INTO radar_match_evidences
                       (evidence_id,match_id,chunk_id,page_start,page_end,section_title,
                        excerpt,match_reason) VALUES (?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), row["match_id"], item.chunk_id,
                     item.page_start, item.page_end,
                     section_titles.get(item.chunk_id), item.text,
                     match_reasons.get(item.chunk_id)),
                )
            saved = db.execute(
                "SELECT * FROM radar_policy_matches WHERE match_id=?", (row["match_id"],)
            ).fetchone()
            return RadarPolicyMatchRecord.model_validate(_public(saved))

    def get_current_match_bundle(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
    ) -> tuple[RadarPolicyMatchRecord, list[RadarMatchEvidenceRecord]] | None:
        """Read one current decision and its evidence in a single snapshot."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
                (event_id, int(self._visible(include_test_data))),
            ).fetchone()
            if event_row is None:
                return None
            row = self._current_match_row(db, user_id, policy_id, event_id, event_row)
            if row is None:
                return None
            evidence_rows = db.execute(
                "SELECT * FROM radar_match_evidences WHERE match_id=? ORDER BY rowid",
                (row["match_id"],),
            ).fetchall()
            evidences = [
                RadarMatchEvidenceRecord.model_validate({
                    **_public(item),
                    "user_id": user_id,
                    "policy_id": policy_id,
                    "event_id": event_id,
                }) for item in evidence_rows
            ]
            return RadarPolicyMatchRecord.model_validate(_public(row)), evidences

    def get_current_policy_match(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
    ) -> RadarPolicyMatchRecord | None:
        """Read only the current, owned R3 decision; hide in-flight/old rows."""
        bundle = self.get_current_match_bundle(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        return bundle[0] if bundle is not None else None

    def get_current_match_evidences(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
    ) -> list[RadarMatchEvidenceRecord]:
        """Read evidence from the same current-version, owned R3 match."""
        bundle = self.get_current_match_bundle(
            user_id, policy_id, event_id, include_test_data=include_test_data
        )
        return bundle[1] if bundle is not None else []

    @staticmethod
    def _explanation_version(
        match_row: sqlite3.Row,
        evidence_rows: list[sqlite3.Row],
    ) -> tuple[str, str]:
        """Bind R4 output to the exact current R3 decision and evidence rows."""
        evidence_payload = [
            {
                "evidence_id": item["evidence_id"],
                "chunk_id": item["chunk_id"],
                "page_start": item["page_start"],
                "page_end": item["page_end"],
                "section_title": item["section_title"],
                "excerpt": item["excerpt"],
                "match_reason": item["match_reason"],
            }
            for item in sorted(evidence_rows, key=lambda row: row["evidence_id"])
        ]
        evidence_json = json.dumps(
            evidence_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        evidence_fingerprint = hashlib.sha256(evidence_json.encode("utf-8")).hexdigest()
        version_payload = {
            "schema": "radar-r4-explanation-v1",
            "match_id": match_row["match_id"],
            "match_version": match_row["match_version"],
            "match_status": match_row["match_status"],
            "relevance_level": match_row["relevance_level"],
            "relevance_score": match_row["relevance_score"],
            "match_reason": match_row["match_reason"],
            "matched_topics": json.loads(match_row["matched_topics"] or "[]"),
            "evidence_fingerprint": evidence_fingerprint,
        }
        version_json = json.dumps(
            version_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(version_json.encode("utf-8")).hexdigest(), evidence_fingerprint

    def _current_explanation_source(
        self,
        db: sqlite3.Connection,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool,
    ) -> tuple[sqlite3.Row, sqlite3.Row, list[sqlite3.Row], str, str] | None:
        event_row = db.execute(
            "SELECT * FROM radar_events WHERE event_id=? AND (is_test_data=0 OR ?)",
            (event_id, int(self._visible(include_test_data))),
        ).fetchone()
        if event_row is None:
            return None
        match_row = self._current_match_row(db, user_id, policy_id, event_id, event_row)
        if match_row is None or match_row["match_status"] != "matched":
            return None
        evidence_rows = db.execute(
            "SELECT * FROM radar_match_evidences WHERE match_id=? ORDER BY rowid",
            (match_row["match_id"],),
        ).fetchall()
        if not evidence_rows:
            return None
        if any(
            not item["evidence_id"]
            or not item["chunk_id"]
            or not item["excerpt"].strip()
            or item["page_start"] < 1
            or item["page_end"] < item["page_start"]
            for item in evidence_rows
        ):
            return None
        version, evidence_fingerprint = self._explanation_version(match_row, evidence_rows)
        return event_row, match_row, evidence_rows, version, evidence_fingerprint

    @staticmethod
    def _explanation_record(row: sqlite3.Row) -> RadarExplanationRecord:
        content = json.loads(row["content"])
        return RadarExplanationRecord.model_validate({
            **content,
            "explanation_id": row["explanation_id"],
            "user_id": row["user_id"],
            "policy_id": row["policy_id"],
            "event_id": row["event_id"],
            "match_id": row["match_id"],
            "match_version": row["match_version"],
            "evidence_fingerprint": row["evidence_fingerprint"],
            "explanation_version": row["explanation_version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        })

    @staticmethod
    def _validate_explanation_content(
        content: RadarExplanationContent,
        event_row: sqlite3.Row,
        match_row: sqlite3.Row,
        evidence_rows: list[sqlite3.Row],
    ) -> None:
        """Reject stale or corrupted citations even when a stored version matches."""
        prose = [
            content.association_reason,
            *(item.relevance_reason for item in content.similar_clauses),
            *content.limitations,
            *content.action_suggestions,
        ]
        if any(
            _EXPLANATION_PAGE_CLAIM.search(item)
            or _EXPLANATION_SOURCE_CLAIM.search(item)
            or _EXPLANATION_STRONG_CLAIM.search(item)
            or _EXPLANATION_DIRECT_QUOTE.search(item)
            for item in prose
        ):
            raise ValueError("Explanation prose contains unsupported source or risk claims")
        analysis = json.loads(event_row["structured_analysis"])
        if (
            content.event_summary != analysis["summary"]
            or content.match_status != match_row["match_status"]
            or content.relevance_level != match_row["relevance_level"]
            or content.matched_topics != json.loads(match_row["matched_topics"] or "[]")
        ):
            raise ValueError("Explanation changed event or R3 match facts")
        evidence_by_id = {item["evidence_id"]: item for item in evidence_rows}
        cited_ids = set(content.association_evidence_ids)
        if not cited_ids <= evidence_by_id.keys():
            raise ValueError("Explanation cites an unknown evidence ID")
        for clause in content.similar_clauses:
            item = evidence_by_id.get(clause.evidence_id)
            if item is None:
                raise ValueError("Explanation cites an unknown evidence ID")
            if (
                clause.chunk_id != item["chunk_id"]
                or clause.page_start != item["page_start"]
                or clause.page_end != item["page_end"]
                or clause.section_title != item["section_title"]
                or clause.excerpt != item["excerpt"]
            ):
                raise ValueError("Explanation clause provenance differs from R3 evidence")

    def claim_match_explanation(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
        stale_after_seconds: int = 600,
    ) -> RadarExplanationClaim:
        """Claim AI work only for a current, owned R3 match with contract evidence."""
        if stale_after_seconds < 1:
            raise ValueError("stale_after_seconds must be positive")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_owner(db, user_id, policy_id)
            source = self._current_explanation_source(
                db, user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if source is None:
                raise RadarAccessError("Current matched policy with evidence is required")
            event_row, match_row, evidence_rows, version, evidence_fingerprint = source
            event = _event_record(db, event_row)
            match = RadarPolicyMatchRecord.model_validate(_public(match_row))
            evidences = [
                RadarMatchEvidenceRecord.model_validate({
                    **_public(item),
                    "user_id": user_id,
                    "policy_id": policy_id,
                    "event_id": event_id,
                }) for item in evidence_rows
            ]
            old = db.execute(
                """SELECT * FROM radar_match_explanations
                   WHERE user_id=? AND policy_id=? AND event_id=?""",
                (user_id, policy_id, event_id),
            ).fetchone()
            if (
                old is not None
                and old["explanation_version"] == version
                and old["match_id"] == match_row["match_id"]
                and old["match_version"] == match_row["match_version"]
                and old["evidence_fingerprint"] == evidence_fingerprint
            ):
                if old["status"] == "completed" and old["processing_token"] is None:
                    try:
                        current = self._explanation_record(old)
                        self._validate_explanation_content(
                            current, event_row, match_row, evidence_rows
                        )
                    except (ValueError, TypeError, ValidationError, json.JSONDecodeError):
                        current = None
                    if current is not None:
                        return RadarExplanationClaim(event, match, evidences, version, None, current)
                if old["status"] == "processing" and old["processing_token"]:
                    try:
                        started = datetime.fromisoformat(old["processing_started_at"])
                        fresh = datetime.now(timezone.utc) - started < timedelta(
                            seconds=stale_after_seconds
                        )
                    except (TypeError, ValueError):
                        fresh = False
                    if fresh:
                        raise RadarExplanationBusy("Match explanation is already processing")
            token = str(uuid.uuid4())
            now = _now()
            if old is None:
                db.execute(
                    """INSERT INTO radar_match_explanations
                       (explanation_id,user_id,policy_id,event_id,match_id,match_version,
                        evidence_fingerprint,explanation_version,status,processing_token,
                        processing_started_at,completed_at,error_code,attempt_count,content,
                        created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), user_id, policy_id, event_id, match_row["match_id"],
                     match_row["match_version"], evidence_fingerprint, version,
                     "processing", token, now, None, None, 1, None, now, now),
                )
            else:
                db.execute(
                    """UPDATE radar_match_explanations SET match_id=?,match_version=?,
                       evidence_fingerprint=?,explanation_version=?,status='processing',
                       processing_token=?,processing_started_at=?,completed_at=NULL,
                       error_code=NULL,attempt_count=attempt_count+1,content=NULL,updated_at=?
                       WHERE explanation_id=?""",
                    (match_row["match_id"], match_row["match_version"],
                     evidence_fingerprint, version, token, now, now, old["explanation_id"]),
                )
            return RadarExplanationClaim(event, match, evidences, version, token, None)

    def complete_match_explanation(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        token: str,
        version: str,
        content: RadarExplanationContent,
        *,
        include_test_data: bool = False,
    ) -> RadarExplanationRecord:
        """Atomically save only content that cites the still-current R3 evidence."""
        if not token or not version:
            raise ValueError("An explanation claim token and version are required")
        if not isinstance(content, RadarExplanationContent):
            raise TypeError("content must be RadarExplanationContent")
        content = RadarExplanationContent.model_validate(content.model_dump(mode="python"))
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_owner(db, user_id, policy_id)
            source = self._current_explanation_source(
                db, user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if source is None or source[3] != version:
                raise RadarExplanationStaleError("R3 match or evidence changed")
            event_row, match_row, evidence_rows, _, evidence_fingerprint = source
            row = db.execute(
                """SELECT * FROM radar_match_explanations
                   WHERE user_id=? AND policy_id=? AND event_id=?""",
                (user_id, policy_id, event_id),
            ).fetchone()
            if (
                row is None
                or row["status"] != "processing"
                or row["processing_token"] != token
                or row["explanation_version"] != version
                or row["match_id"] != match_row["match_id"]
                or row["match_version"] != match_row["match_version"]
                or row["evidence_fingerprint"] != evidence_fingerprint
            ):
                raise RadarExplanationStaleError("Explanation claim is no longer current")
            self._validate_explanation_content(content, event_row, match_row, evidence_rows)
            now = _now()
            db.execute(
                """UPDATE radar_match_explanations SET status='completed',
                   processing_token=NULL,processing_started_at=NULL,completed_at=?,
                   error_code=NULL,content=?,updated_at=?
                   WHERE explanation_id=? AND status='processing' AND processing_token=?
                     AND explanation_version=?""",
                (now, content.model_dump_json(), now, row["explanation_id"], token, version),
            )
            if db.execute("SELECT changes()").fetchone()[0] != 1:
                raise RadarExplanationStaleError("Explanation claim is no longer current")
            saved = db.execute(
                "SELECT * FROM radar_match_explanations WHERE explanation_id=?",
                (row["explanation_id"],),
            ).fetchone()
            return self._explanation_record(saved)

    def fail_match_explanation(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        token: str,
        version: str,
        error_code: str,
        *,
        include_test_data: bool = False,
    ) -> None:
        """Persist a bounded failure category, allowing a later safe retry."""
        allowed = {
            "timeout", "network", "api_error", "invalid_json", "invalid_schema",
            "invalid_citations", "invalid_explanation", "unexpected",
        }
        if error_code not in allowed:
            raise ValueError("Invalid explanation error category")
        if not token or not version:
            raise ValueError("An explanation claim token and version are required")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_owner(db, user_id, policy_id)
            source = self._current_explanation_source(
                db, user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if source is None or source[3] != version:
                raise RadarExplanationStaleError("R3 match or evidence changed")
            db.execute(
                """UPDATE radar_match_explanations SET status='failed',
                   processing_token=NULL,processing_started_at=NULL,error_code=?,
                   content=NULL,completed_at=NULL,updated_at=?
                   WHERE user_id=? AND policy_id=? AND event_id=?
                     AND status='processing' AND processing_token=?
                     AND explanation_version=?""",
                (error_code, _now(), user_id, policy_id, event_id, token, version),
            )
            if db.execute("SELECT changes()").fetchone()[0] != 1:
                raise RadarExplanationStaleError("Explanation claim is no longer current")

    def get_current_match_explanation(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
    ) -> RadarExplanationRecord | None:
        """Return completed R4 content only while owner, R3 version and evidence agree."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            source = self._current_explanation_source(
                db, user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if source is None:
                return None
            event_row, match_row, evidence_rows, version, evidence_fingerprint = source
            row = db.execute(
                """SELECT * FROM radar_match_explanations
                   WHERE user_id=? AND policy_id=? AND event_id=? AND match_id=?
                     AND match_version=? AND explanation_version=? AND evidence_fingerprint=?
                     AND status='completed' AND processing_token IS NULL""",
                (user_id, policy_id, event_id, match_row["match_id"],
                 match_row["match_version"], version, evidence_fingerprint),
            ).fetchone()
            if row is None:
                return None
            try:
                current = self._explanation_record(row)
                self._validate_explanation_content(
                    current, event_row, match_row, evidence_rows
                )
                return current
            except (ValueError, TypeError, ValidationError, json.JSONDecodeError):
                return None

    def get_match_explanation_state(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        *,
        include_test_data: bool = False,
    ) -> dict[str, Any] | None:
        """Read a current attempt's status without returning stale or private content."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            source = self._current_explanation_source(
                db, user_id, policy_id, event_id, include_test_data=include_test_data
            )
            if source is None:
                return None
            _, match_row, _, version, evidence_fingerprint = source
            row = db.execute(
                """SELECT explanation_id,status,error_code,attempt_count,updated_at
                   FROM radar_match_explanations
                   WHERE user_id=? AND policy_id=? AND event_id=? AND match_id=?
                     AND match_version=? AND explanation_version=? AND evidence_fingerprint=?""",
                (user_id, policy_id, event_id, match_row["match_id"],
                 match_row["match_version"], version, evidence_fingerprint),
            ).fetchone()
            return dict(row) if row is not None else None

    def upsert_policy_match(
        self,
        user_id: str,
        policy_id: str,
        event_id: str,
        match_status: str,
        *,
        relevance_score: float | None = None,
        relevance_level: str | None = None,
        match_reason: str | None = None,
        include_test_data: bool = False,
    ) -> RadarPolicyMatchRecord:
        if match_status not in {"matched", "not_matched", "insufficient_evidence"}:
            raise ValueError("Invalid match status")
        if relevance_score is not None and not 0 <= relevance_score <= 1:
            raise ValueError("relevance_score must be between 0 and 1")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db, user_id, policy_id)
            self._require_event(db, event_id, include_test_data=self._visible(include_test_data))
            existing = db.execute(
                "SELECT * FROM radar_policy_matches WHERE user_id=? AND policy_id=? AND event_id=?",
                (user_id, policy_id, event_id),
            ).fetchone()
            if existing is not None and (
                existing["match_version"] is not None
                or existing["matching_token"] is not None
            ):
                raise RadarAccessError("Versioned R3 match requires the R3 commit method")
            if existing is None:
                match_id = str(uuid.uuid4())
                now = _now()
                db.execute(
                    """INSERT INTO radar_policy_matches
                       (match_id,user_id,policy_id,event_id,match_status,relevance_score,
                        relevance_level,match_reason,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (match_id,user_id,policy_id,event_id,match_status,relevance_score,
                     relevance_level,match_reason,now,now),
                )
            else:
                match_id = existing["match_id"]
                changed = any((
                    existing["match_status"] != match_status,
                    existing["relevance_score"] != relevance_score,
                    existing["relevance_level"] != relevance_level,
                    existing["match_reason"] != match_reason,
                ))
                if changed:
                    db.execute("DELETE FROM radar_match_evidences WHERE match_id=?", (match_id,))
                    db.execute(
                        """UPDATE radar_policy_matches SET match_status=?,relevance_score=?,
                           relevance_level=?,match_reason=?,updated_at=? WHERE match_id=?""",
                        (match_status,relevance_score,relevance_level,match_reason,_now(),match_id),
                    )
            row = db.execute("SELECT * FROM radar_policy_matches WHERE match_id=?", (match_id,)).fetchone()
            return RadarPolicyMatchRecord.model_validate(_public(row))

    def get_policy_match(
        self, user_id: str, match_id: str, *, include_test_data: bool = False
    ) -> RadarPolicyMatchRecord | None:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            row = db.execute(
                """SELECT m.* FROM radar_policy_matches m
                   JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
                   JOIN radar_events e ON e.event_id=m.event_id
                   WHERE m.match_id=? AND m.user_id=? AND (e.is_test_data=0 OR ?)""",
                (match_id,user_id,int(self._visible(include_test_data))),
            ).fetchone()
            if row is None:
                return None
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=?", (row["event_id"],)
            ).fetchone()
            if not self._visible_legacy_or_current_match(db, row, event_row):
                return None
            return RadarPolicyMatchRecord.model_validate(_public(row))

    def list_user_matches(
        self, user_id: str, *, event_id: str | None = None, include_test_data: bool = False
    ) -> list[RadarPolicyMatchRecord]:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT m.* FROM radar_policy_matches m
                   JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
                   JOIN radar_events e ON e.event_id=m.event_id
                   WHERE m.user_id=? AND (? IS NULL OR m.event_id=?) AND (e.is_test_data=0 OR ?)
                   ORDER BY m.created_at DESC,m.match_id""",
                (user_id,event_id,event_id,int(self._visible(include_test_data))),
            ).fetchall()
            event_rows: dict[str, sqlite3.Row] = {}
            visible = []
            for row in rows:
                current_event = event_rows.get(row["event_id"])
                if current_event is None:
                    current_event = db.execute(
                        "SELECT * FROM radar_events WHERE event_id=?", (row["event_id"],)
                    ).fetchone()
                    event_rows[row["event_id"]] = current_event
                if self._visible_legacy_or_current_match(db, row, current_event):
                    visible.append(RadarPolicyMatchRecord.model_validate(_public(row)))
            return visible

    def list_user_events(
        self, user_id: str, *, include_test_data: bool = False
    ) -> list[RadarEventRecord]:
        """Distinct accessible matched events; unrelated results are excluded."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT DISTINCT e.* FROM radar_events e
                   JOIN radar_policy_matches m ON m.event_id=e.event_id
                   JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
                   WHERE m.user_id=? AND m.match_status='matched' AND (e.is_test_data=0 OR ?)
                   ORDER BY e.published_at DESC,e.event_id""",
                (user_id,int(self._visible(include_test_data))),
            ).fetchall()
            return [
                _event_record(db, row)
                for row in rows
                if self._has_visible_matched_policy(db, user_id, row)
            ]

    def save_match_evidences(
        self,
        user_id: str,
        match_id: str,
        evidence_pack: EvidencePack,
        *,
        match_reasons: dict[str, str] | None = None,
        include_test_data: bool = False,
    ) -> list[RadarMatchEvidenceRecord]:
        """Replace evidence using text/provenance from an EvidenceBuilder pack.

        Caller-supplied reason text may explain relevance, but the excerpt,
        chunk ID and pages always come from EvidenceItem, not a generated answer.
        """
        if not isinstance(evidence_pack, EvidencePack):
            raise TypeError("evidence_pack must be an EvidencePack")
        match_reasons = match_reasons or {}
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT m.policy_id,m.match_status,m.match_version,m.matching_token
                   FROM radar_policy_matches m
                   JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
                   JOIN radar_events e ON e.event_id=m.event_id
                   WHERE m.match_id=? AND m.user_id=? AND (e.is_test_data=0 OR ?)""",
                (match_id,user_id,int(self._visible(include_test_data))),
            ).fetchone()
            if row is None:
                raise RadarAccessError("Match does not exist or policy is no longer owned")
            if row["match_version"] is not None or row["matching_token"] is not None:
                raise RadarAccessError("Versioned R3 match requires the R3 commit method")
            if row["match_status"] != "matched":
                raise ValueError("Only matched policies can hold evidences")
            if evidence_pack.policy_id != row["policy_id"]:
                raise ValueError("EvidencePack policy_id differs from match policy_id")
            seen: set[str] = set()
            for item in evidence_pack.evidences:
                if (
                    item.policy_id != row["policy_id"]
                    or not item.chunk_id
                    or item.page_start < 1
                    or item.page_end < item.page_start
                    or not item.text.strip()
                    or item.chunk_id in seen
                ):
                    raise ValueError("Invalid or duplicate EvidenceItem provenance")
                seen.add(item.chunk_id)
            db.execute("DELETE FROM radar_match_evidences WHERE match_id=?", (match_id,))
            for item in evidence_pack.evidences:
                db.execute(
                    """INSERT INTO radar_match_evidences
                       (evidence_id,match_id,chunk_id,page_start,page_end,section_title,
                        excerpt,match_reason) VALUES (?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()),match_id,item.chunk_id,item.page_start,item.page_end,
                     None,item.text,match_reasons.get(item.chunk_id)),
                )
            rows = db.execute(
                "SELECT * FROM radar_match_evidences WHERE match_id=? ORDER BY rowid",
                (match_id,),
            ).fetchall()
            return [RadarMatchEvidenceRecord.model_validate(_public(item)) for item in rows]

    def get_match_evidences(
        self, user_id: str, match_id: str, *, include_test_data: bool = False
    ) -> list[RadarMatchEvidenceRecord]:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            match_row = db.execute(
                """SELECT m.* FROM radar_policy_matches m
                   JOIN policy_owners p ON p.policy_id=m.policy_id AND p.user_id=m.user_id
                   JOIN radar_events e ON e.event_id=m.event_id
                   WHERE m.match_id=? AND m.user_id=? AND (e.is_test_data=0 OR ?)""",
                (match_id, user_id, int(self._visible(include_test_data))),
            ).fetchone()
            if match_row is None:
                return []
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=?", (match_row["event_id"],)
            ).fetchone()
            if not self._visible_legacy_or_current_match(db, match_row, event_row):
                return []
            rows = db.execute(
                "SELECT * FROM radar_match_evidences WHERE match_id=? ORDER BY rowid",
                (match_id,),
            ).fetchall()
            return [RadarMatchEvidenceRecord.model_validate(_public(row)) for row in rows]

    def set_user_state(
        self,
        user_id: str,
        event_id: str,
        *,
        is_read: bool | None = None,
        is_saved: bool | None = None,
        include_test_data: bool = False,
    ) -> RadarUserStateRecord:
        if is_read is None and is_saved is None:
            raise ValueError("At least one state change is required")
        if is_read is not None and type(is_read) is not bool:
            raise ValueError("is_read must be bool")
        if is_saved is not None and type(is_saved) is not bool:
            raise ValueError("is_saved must be bool")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            self._require_event(db, event_id, include_test_data=self._visible(include_test_data))
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=?", (event_id,)
            ).fetchone()
            if not self._has_visible_matched_policy(db, user_id, event_row):
                raise RadarAccessError("Event has no matched policy owned by user")
            old = db.execute(
                "SELECT is_read,is_saved FROM radar_user_states WHERE user_id=? AND event_id=?",
                (user_id,event_id),
            ).fetchone()
            read = int(is_read) if is_read is not None else (old["is_read"] if old else 0)
            saved = int(is_saved) if is_saved is not None else (old["is_saved"] if old else 0)
            db.execute(
                """INSERT INTO radar_user_states(user_id,event_id,is_read,is_saved,updated_at)
                   VALUES (?,?,?,?,?) ON CONFLICT(user_id,event_id) DO UPDATE SET
                   is_read=excluded.is_read,is_saved=excluded.is_saved,updated_at=excluded.updated_at""",
                (user_id,event_id,read,saved,_now()),
            )
            row = db.execute(
                "SELECT * FROM radar_user_states WHERE user_id=? AND event_id=?",
                (user_id,event_id),
            ).fetchone()
            return RadarUserStateRecord.model_validate(_public(row))

    def get_user_state(
        self, user_id: str, event_id: str, *, include_test_data: bool = False
    ) -> RadarUserStateRecord | None:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            row = db.execute(
                """SELECT s.* FROM radar_user_states s
                   JOIN radar_events e ON e.event_id=s.event_id
                   WHERE s.user_id=? AND s.event_id=? AND (e.is_test_data=0 OR ?)""",
                (user_id,event_id,int(self._visible(include_test_data))),
            ).fetchone()
            if row is None:
                return None
            event_row = db.execute(
                "SELECT * FROM radar_events WHERE event_id=?", (event_id,)
            ).fetchone()
            if not self._has_visible_matched_policy(db, user_id, event_row):
                return None
            return RadarUserStateRecord.model_validate(_public(row))

    def create_scan_run(
        self,
        user_id: str,
        *,
        planned_event_count: int | None = None,
        planned_policy_count: int | None = None,
        planned_task_count: int | None = None,
    ) -> RadarScanRunRecord:
        """Start a scan; an explicit R6 plan covers ready policies only.

        Calls without a plan retain the R1 completion rule for compatibility.
        The service records its bounded event-policy plan before any work.
        """
        plan = (planned_event_count, planned_policy_count, planned_task_count)
        if any(value is not None for value in plan):
            if any(type(value) is not int or value < 0 for value in plan):
                raise ValueError("A scan plan requires nonnegative integer counts")
            if planned_task_count != planned_event_count * planned_policy_count:
                raise ValueError("Planned tasks must cover each selected event-policy pair")
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            self._require_user(db, user_id)
            scan_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO radar_scan_runs
                   (scan_id,user_id,status,started_at,finished_at,error_message,
                    scanned_policy_count,failed_policy_count,
                    planned_event_count,planned_policy_count,planned_task_count)
                   VALUES (?,?, 'running', ?,NULL,NULL,0,0,?,?,?)""",
                (scan_id,user_id,_now(),*plan),
            )
            return RadarScanRunRecord.model_validate(
                _public(db.execute("SELECT * FROM radar_scan_runs WHERE scan_id=?", (scan_id,)).fetchone())
            )

    def finish_scan_run(
        self,
        user_id: str,
        scan_id: str,
        *,
        status: str,
        scanned_policy_count: int,
        failed_policy_count: int,
        error_message: str | None = None,
        stats: RadarScanRunStats | dict[str, Any] | None = None,
    ) -> RadarScanRunRecord:
        if status not in {"completed", "partial_failed", "failed"}:
            raise ValueError("Scan must finish with a terminal status")
        if type(scanned_policy_count) is not int or type(failed_policy_count) is not int or (
            scanned_policy_count < 0 or failed_policy_count < 0
        ):
            raise ValueError("Scan counts cannot be negative")
        if status == "completed" and failed_policy_count != 0:
            raise ValueError("A completed scan cannot have failed policies")
        observed = RadarScanRunStats.model_validate(stats) if stats is not None else None
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT * FROM radar_scan_runs WHERE scan_id=? AND user_id=?",
                (scan_id,user_id),
            ).fetchone()
            if previous is None:
                raise RadarAccessError("Scan does not belong to user")
            if previous["status"] != "running":
                raise ValueError("Scan is already finished")
            has_plan = previous["planned_event_count"] is not None
            if has_plan != (observed is not None):
                raise ValueError("Planned scans require observed scan statistics")
            if has_plan:
                assert observed is not None
                if (
                    observed.scanned_event_count > previous["planned_event_count"]
                    or scanned_policy_count > previous["planned_policy_count"]
                    or failed_policy_count > previous["planned_policy_count"]
                ):
                    raise ValueError("Observed scan scope exceeds its plan")
                successful_tasks = (
                    observed.matched_count + observed.not_matched_count
                    + observed.insufficient_evidence_count
                )
                terminal_tasks = (
                    successful_tasks + observed.failure_count
                    - observed.explanation_fallback_count
                )
                if terminal_tasks > previous["planned_task_count"]:
                    raise ValueError("Observed tasks exceed the scan plan")
                if status == "completed" and (
                    observed.failure_count != 0
                    or failed_policy_count != 0
                    or observed.scanned_event_count != previous["planned_event_count"]
                    or scanned_policy_count != previous["planned_policy_count"]
                    or terminal_tasks != previous["planned_task_count"]
                ):
                    raise ValueError("A completed scan must cover all planned tasks without failures")
                if status == "partial_failed" and (successful_tasks == 0 or observed.failure_count == 0):
                    raise ValueError("partial_failed requires successful tasks and failures")
            else:
                if status == "partial_failed" and (
                    failed_policy_count == 0 or scanned_policy_count == 0
                ):
                    raise ValueError("partial_failed requires successes and failures")
            if status == "completed" and not has_plan:
                owned_count = db.execute(
                    "SELECT COUNT(*) FROM policy_owners WHERE user_id=?", (user_id,)
                ).fetchone()[0]
                if scanned_policy_count != owned_count:
                    raise ValueError("A completed scan must cover every currently owned policy")
            if observed is None:
                db.execute(
                    """UPDATE radar_scan_runs SET status=?,finished_at=?,error_message=?,
                       scanned_policy_count=?,failed_policy_count=? WHERE scan_id=? AND user_id=?""",
                    (status,_now(),error_message,scanned_policy_count,failed_policy_count,scan_id,user_id),
                )
            else:
                db.execute(
                    """UPDATE radar_scan_runs SET status=?,finished_at=?,error_message=?,
                       scanned_policy_count=?,failed_policy_count=?,scanned_event_count=?,
                       matched_count=?,not_matched_count=?,insufficient_evidence_count=?,
                       failure_count=?,explanation_fallback_count=?,explanation_pending_count=?,
                       duration_ms=?,llm_request_count=?,token_usage_status=?,
                       llm_prompt_tokens=?,llm_completion_tokens=?,llm_total_tokens=?
                       WHERE scan_id=? AND user_id=?""",
                    (
                        status,_now(),error_message,scanned_policy_count,failed_policy_count,
                        observed.scanned_event_count,observed.matched_count,
                        observed.not_matched_count,observed.insufficient_evidence_count,
                        observed.failure_count,observed.explanation_fallback_count,
                        observed.explanation_pending_count,observed.duration_ms,
                        observed.llm_request_count,observed.token_usage_status,
                        observed.llm_prompt_tokens,observed.llm_completion_tokens,
                        observed.llm_total_tokens,scan_id,user_id,
                    ),
                )
            return RadarScanRunRecord.model_validate(
                _public(db.execute("SELECT * FROM radar_scan_runs WHERE scan_id=?", (scan_id,)).fetchone())
            )

    def get_scan_run(self, user_id: str, scan_id: str) -> RadarScanRunRecord | None:
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM radar_scan_runs WHERE user_id=? AND scan_id=?", (user_id,scan_id)
            ).fetchone()
            return RadarScanRunRecord.model_validate(_public(row)) if row else None

    def get_scan_state(self, user_id: str) -> dict[str, Any]:
        """Return ``never_scanned`` if absent and last *complete* scan time."""
        with self._connect() as db:
            db.row_factory = sqlite3.Row
            latest = db.execute(
                """SELECT * FROM radar_scan_runs WHERE user_id=?
                   ORDER BY started_at DESC,rowid DESC LIMIT 1""", (user_id,)
            ).fetchone()
            completed = db.execute(
                """SELECT finished_at FROM radar_scan_runs WHERE user_id=? AND status='completed'
                   AND failed_policy_count=0 AND failure_count=0
                   ORDER BY finished_at DESC LIMIT 1""", (user_id,)
            ).fetchone()
            return {
                "status": latest["status"] if latest else "never_scanned",
                "latest_run": RadarScanRunRecord.model_validate(_public(latest)) if latest else None,
                "last_completed_at": completed["finished_at"] if completed else None,
            }

    def cleanup_policy(self, user_id: str, policy_id: str) -> int:
        """Explicitly erase a policy's matches/evidence, even after unbinding.

        Evidence cascades from matches. User ID is mandatory to prevent a caller
        from cleaning another user's Radar results.
        """
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "DELETE FROM radar_policy_matches WHERE user_id=? AND policy_id=?",
                (user_id,policy_id),
            )
            return cursor.rowcount
