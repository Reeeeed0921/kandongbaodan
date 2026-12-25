#!/usr/bin/env python3
"""Bounded, operator-only Radar scan, review and result export.

Every command names an existing SQLite database. Scans name one user and a
finite event selection; they preview by default. Mock fixtures are accepted
only with ``--test-environment`` against an isolated development database.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import BASE_DIR, settings  # noqa: E402
from app.llm.radar_deepseek import DeepSeekRadarGenerator  # noqa: E402
from app.llm.radar_explanation_deepseek import RadarDeepSeekExplanationGenerator  # noqa: E402
from app.schemas.radar import (  # noqa: E402
    RadarClauseType,
    RadarEventType,
    RadarInformationBasis,
    RadarInsuranceType,
    RadarSourceVerificationStatus,
)
from app.schemas.retrieval import RerankedResult  # noqa: E402
from app.services.document_chunker import DocumentChunkerService  # noqa: E402
from app.services.radar_explanation import RadarExplanationService  # noqa: E402
from app.services.radar_matching import RadarMatchingService  # noqa: E402
from app.services.radar_processor import RadarProcessor  # noqa: E402
from app.services.radar_store import RadarStore  # noqa: E402


MAX_EVENTS = 20
MAX_REAL_LLM_REQUESTS = 10
_REAL_LLM_GATE = "RADAR_ENABLE_REAL_LLM_SMOKE"
_REAL_RETRIEVAL_GATE = "RADAR_ENABLE_REAL_RETRIEVAL_SMOKE"
_CLOUD_RETRIEVAL_GATE = "RADAR_ENABLE_CLOUD_RETRIEVAL_SMOKE"


class CLIError(ValueError):
    """A safe operator-facing validation error with no event or key content."""


class OfflineFixtureAnalyzer:
    """Deterministic R2 fixture output, accepted only in isolated Mock mode.

    It is intentionally narrow: fields are copied from the fixture or emitted
    only when their literal terms occur in the input. RadarProcessor still
    applies the full strict R2 validation before persistence.
    """

    llm_call_count = 0

    def analyze(self, event: Any) -> dict[str, Any]:
        if not event.is_test_data:
            raise CLIError("Offline fixture analyzer accepts only Mock events")
        text = f"{event.title}。{event.content}"
        try:
            insurance_type = RadarInsuranceType(event.insurance_type).value
        except (ValueError, TypeError):
            insurance_type = None
        if event.event_type in {RadarEventType.CLAIM_DISPUTE, RadarEventType.CONSUMER_COMPLAINT}:
            basis = RadarInformationBasis.CONSUMER_ALLEGATION.value
        elif event.event_type == RadarEventType.COMPANY_NOTICE:
            basis = RadarInformationBasis.COMPANY_STATEMENT.value
        elif event.event_type == RadarEventType.MEDIA_REPORT:
            basis = RadarInformationBasis.MEDIA_REPORT.value
        else:
            basis = RadarInformationBasis.UNCONFIRMED.value
        clauses: list[str] = []
        for marker, clause in (
            ("定义", RadarClauseType.DISEASE_DEFINITION.value),
            ("理赔条件", RadarClauseType.CLAIM_CONDITION.value),
            ("给付条件", RadarClauseType.CLAIM_CONDITION.value),
            ("保障责任", RadarClauseType.COVERAGE_SCOPE.value),
            ("道路救援", RadarClauseType.COVERAGE_SCOPE.value),
        ):
            if marker in text and clause not in clauses:
                clauses.append(clause)
        disease_terms = [term for term in ("恶性肿瘤",) if term in text]
        keywords = list(dict.fromkeys(
            item for item in (event.keywords or [])
            if item and len(item) <= 80 and "http" not in item.lower()
        ))[:20]
        return {
            "summary": event.title[:180],
            "insurance_type": insurance_type,
            "companies": [],
            "products": [],
            "disease_terms": disease_terms,
            "clause_types": clauses,
            "dispute_points": [],
            "keywords": keywords,
            "consumer_impact": None,
            "information_basis": basis,
        }


class OfflineFixtureRetrieval:
    """Return only literal persisted Mock chunk text; no Milvus or reranker."""

    def __init__(self, chunker: DocumentChunkerService) -> None:
        self.chunker = chunker
        self.calls = 0

    def retrieve_reranked(
        self, policy_id: str, query: str, mode: str = "hybrid", top_k: int | None = None
    ) -> list[RerankedResult]:
        del query, mode
        self.calls += 1
        manifest = self.chunker.load_chunked(policy_id)
        if manifest is None or manifest.policy_id != policy_id:
            return []
        return [
            RerankedResult(
                chunk_id=chunk.chunk_id,
                policy_id=policy_id,
                text=chunk.text,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                source_file=manifest.source_file,
                retrieval_score=0.0,
                retrieval_rank=index,
                reranker_score=0.0,
                rerank_rank=index,
            )
            for index, chunk in enumerate(manifest.chunks[: top_k or 5], start=1)
        ]


class OfflineFixtureExplanation:
    """R4 fixture prose referring exclusively to actual R3 evidence IDs."""

    llm_call_count = 0
    usage_observation_count = 0

    def explain(self, event: Any, match: Any) -> dict[str, Any]:
        if not event.is_test_data:
            raise CLIError("Offline fixture explanation accepts only Mock events")
        return {
            "association_reason": "模拟事件主题与所列合同条款有关，需人工核对完整合同。",
            "similar_clauses": [
                {
                    "evidence_id": evidence.evidence_id,
                    "relevance_reason": "该合同原文涉及模拟事件讨论的保障主题。",
                }
                for evidence in match.evidences[:12]
            ],
            "limitations": ["此为模拟链路验证，不能用于判断真实理赔结果。"],
            "action_suggestions": ["核对完整合同原文并人工复核。"],
        }


def _existing_db(path: Path, *, test_environment: bool) -> Path:
    db = path.expanduser().resolve()
    if not db.is_file():
        raise CLIError("--db must name an existing SQLite file; import events first")
    configured = (settings.data_dir / "auth.sqlite3").resolve()
    if test_environment:
        if settings.app_env.strip().lower() != "development":
            raise CLIError("--test-environment requires APP_ENV=development")
        if db == configured:
            raise CLIError("Mock scanning requires an isolated --db outside DATA_DIR/auth.sqlite3")
        test_root = settings.data_dir.resolve()
        if test_root == (BASE_DIR / "data").resolve() or not db.is_relative_to(test_root):
            raise CLIError("Mock scanning requires a separate DATA_DIR containing --db")
        if not all(
            Path(folder).resolve().is_relative_to(test_root)
            for folder in (settings.uploads_dir, settings.parsed_dir, settings.vector_store_dir)
        ):
            raise CLIError("Mock scan storage paths must remain inside the separate DATA_DIR")
    try:
        with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as connection:
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "radar_events" not in tables or "users" not in tables:
                raise CLIError("--db is not an initialized Radar SQLite database")
            real_count = connection.execute(
                "SELECT COUNT(*) FROM radar_events WHERE is_test_data=0"
            ).fetchone()[0]
            mock_count = connection.execute(
                "SELECT COUNT(*) FROM radar_events WHERE is_test_data=1"
            ).fetchone()[0]
    except sqlite3.DatabaseError:
        raise CLIError("--db is not a readable Radar SQLite database") from None
    if test_environment and real_count:
        raise CLIError("Mock test database contains formal events")
    if not test_environment and mock_count:
        raise CLIError("Formal scan database contains Mock events")
    return db


def _user_exists(db: Path, user_id: str) -> bool:
    with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as connection:
        return connection.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is not None


def _real_llm_allowed(args: argparse.Namespace, *, max_events: int) -> bool:
    if not args.allow_real_llm:
        if args.max_llm_requests:
            raise CLIError("--max-llm-requests requires --allow-real-llm")
        return False
    if args.fake_llm:
        raise CLIError("--fake-llm and --allow-real-llm cannot be combined")
    if os.getenv(_REAL_LLM_GATE) != "1":
        raise CLIError(f"Real LLM requires {_REAL_LLM_GATE}=1")
    if not 1 <= args.max_llm_requests <= MAX_REAL_LLM_REQUESTS:
        raise CLIError(f"Real LLM requires --max-llm-requests between 1 and {MAX_REAL_LLM_REQUESTS}")
    if max_events > 2:
        raise CLIError("Real LLM smoke is limited to at most two events per command")
    return True


def _real_retrieval_allowed(args: argparse.Namespace) -> bool:
    if args.fake_retrieval and args.allow_real_retrieval:
        raise CLIError("--fake-retrieval and --allow-real-retrieval cannot be combined")
    if not args.allow_real_retrieval:
        return False
    if os.getenv(_REAL_RETRIEVAL_GATE) != "1":
        raise CLIError(f"Real retrieval requires {_REAL_RETRIEVAL_GATE}=1")
    return True


def _cloud_retrieval_allowed(args: argparse.Namespace) -> bool:
    if args.fake_retrieval and args.allow_cloud_retrieval:
        raise CLIError("--fake-retrieval and --allow-cloud-retrieval cannot be combined")
    if not args.allow_cloud_retrieval:
        return False
    if not args.allow_real_retrieval:
        raise CLIError("--allow-cloud-retrieval requires --allow-real-retrieval")
    if os.getenv(_CLOUD_RETRIEVAL_GATE) != "1":
        raise CLIError(f"Cloud retrieval requires {_CLOUD_RETRIEVAL_GATE}=1")
    return True


def _test_modes(args: argparse.Namespace) -> None:
    if (args.fake_llm or args.fake_retrieval) and not args.test_environment:
        raise CLIError("Fake services require --test-environment")
    if args.fake_llm != args.fake_retrieval and args.command == "scan":
        raise CLIError("Offline Mock scan requires both --fake-llm and --fake-retrieval")


def _safe_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _construct_services(
    store: RadarStore, *, fake_llm: bool, fake_retrieval: bool, real_llm: bool
) -> tuple[RadarProcessor | None, RadarMatchingService, RadarExplanationService]:
    chunker = DocumentChunkerService()
    retrieval = OfflineFixtureRetrieval(chunker) if fake_retrieval else None
    matching = RadarMatchingService(store, chunker=chunker, retrieval_pipeline=retrieval)
    if fake_llm:
        processor = RadarProcessor(store, OfflineFixtureAnalyzer())
        explanation = RadarExplanationService(
            store, matching, generator=OfflineFixtureExplanation()
        )
    elif real_llm:
        processor = RadarProcessor(store, DeepSeekRadarGenerator(max_retries=0))
        explanation = RadarExplanationService(
            store, matching, generator=RadarDeepSeekExplanationGenerator(max_retries=0)
        )
    else:
        processor = None
        explanation = RadarExplanationService(store, matching)
    return processor, matching, explanation


def _scan(args: argparse.Namespace, store: RadarStore, db: Path) -> int:
    from app.services.radar_scan import RadarScanSafetyError, RadarScanService

    if not _user_exists(db, args.user_id):
        raise CLIError("--user-id does not exist in --db")
    _test_modes(args)
    if args.event_id and len(args.event_id) > args.max_events:
        raise CLIError("Number of --event-id values exceeds --max-events")
    event_ids = list(dict.fromkeys(args.event_id)) if args.event_id else None
    if args.event_id and len(event_ids) != len(args.event_id):
        raise CLIError("Duplicate --event-id values are not allowed")
    real_llm = _real_llm_allowed(args, max_events=args.max_events)
    real_retrieval = _real_retrieval_allowed(args)
    cloud_retrieval = _cloud_retrieval_allowed(args)
    if args.execute and not args.fake_retrieval and not real_retrieval:
        raise CLIError("Execution with real retrieval requires --allow-real-retrieval")
    processor, matching, explanation = _construct_services(
        store,
        fake_llm=args.fake_llm,
        fake_retrieval=args.fake_retrieval,
        real_llm=real_llm and args.execute,
    )
    try:
        result = RadarScanService(
            store, matching, explanation, processor=processor
        ).execute(
            args.user_id,
            event_ids=event_ids,
            max_events=args.max_events,
            include_test_data=args.test_environment,
            dry_run=not args.execute,
            allow_real_llm=real_llm and args.execute,
            max_llm_requests=args.max_llm_requests if args.execute else 0,
            allow_real_retrieval=real_retrieval and args.execute,
            allow_cloud_retrieval=cloud_retrieval and args.execute,
        )
    except RadarScanSafetyError as exc:
        raise CLIError(str(exc)) from None
    print(_safe_json(asdict(result)))
    return 0 if result.status in {"completed", "dry_run"} else 1


def _prepare_event(args: argparse.Namespace, store: RadarStore) -> int:
    if args.fake_llm and not args.test_environment:
        raise CLIError("--fake-llm requires --test-environment")
    real_llm = _real_llm_allowed(args, max_events=1)
    event = store.get_event(args.event_id, include_test_data=args.test_environment)
    if event is None or event.is_test_data != args.test_environment:
        raise CLIError("Event is unavailable in the selected environment")
    if not args.execute:
        print(_safe_json({
            "mode": "dry_run", "event_id": args.event_id,
            "processing_status": event.processing_status,
            "publication_status": event.publication_status.value,
            "llm_request_count": 0,
        }))
        return 0
    if not args.fake_llm and not real_llm:
        raise CLIError("Preparation requires --fake-llm or explicitly enabled real LLM")
    generator = OfflineFixtureAnalyzer() if args.fake_llm else DeepSeekRadarGenerator(max_retries=0)
    result = RadarProcessor(store, generator).process_event(
        args.event_id, include_test_data=args.test_environment
    )
    print(_safe_json({
        "event_id": args.event_id,
        "status": result.status,
        "error_code": result.error_code,
        "llm_request_count": getattr(generator, "llm_call_count", 0),
    }))
    return 1 if result.status == "failed" else 0


def _review_source(args: argparse.Namespace, store: RadarStore) -> int:
    event = store.get_event(args.event_id)
    if event is None or event.is_test_data:
        raise CLIError("Only formal events can receive source review")
    if args.source_id not in {source.source_id for source in event.sources}:
        raise CLIError("Source is not attached to this event")
    if not args.confirm_source_checked:
        raise CLIError("Manual source check requires --confirm-source-checked")
    if not args.execute:
        print(_safe_json({"mode": "dry_run", "event_id": args.event_id,
                          "source_id": args.source_id, "status": args.verification_status}))
        return 0
    result = store.review_event_source(
        args.event_id, args.source_id,
        RadarSourceVerificationStatus(args.verification_status), args.reviewed_by,
    )
    print(_safe_json({"event_id": args.event_id, "source_id": args.source_id,
                      "verification_status": result.verification_status.value}))
    return 0


def _publish(args: argparse.Namespace, store: RadarStore) -> int:
    event = store.get_event(args.event_id)
    if event is None or event.is_test_data:
        raise CLIError("Only formal events can be published")
    if not (args.confirm_source_reviewed and args.confirm_content_publishable):
        raise CLIError("Publication requires both manual review confirmations")
    if not event.sources or any(
        source.verification_status == RadarSourceVerificationStatus.UNVERIFIED
        or source.source_reviewed_at is None
        or not source.source_reviewed_by
        for source in event.sources
    ):
        raise CLIError("Every source requires a recorded manual provenance review")
    if event.processing_status != "completed" or event.structured_analysis is None:
        raise CLIError("Current R2 analysis is required before publication")
    if not args.execute:
        print(_safe_json({"mode": "dry_run", "event_id": args.event_id,
                          "publication_status": event.publication_status.value}))
        return 0
    published = store.publish_event(args.event_id, args.reviewed_by)
    print(_safe_json({"event_id": args.event_id,
                      "publication_status": published.publication_status.value,
                      "reviewed_by": published.reviewed_by}))
    return 0


def _withdraw(args: argparse.Namespace, store: RadarStore) -> int:
    event = store.get_event(args.event_id)
    if event is None or event.is_test_data:
        raise CLIError("Only formal events can be withdrawn")
    if not args.execute:
        print(_safe_json({"mode": "dry_run", "event_id": args.event_id,
                          "publication_status": event.publication_status.value}))
        return 0
    withdrawn = store.unpublish_event(args.event_id, args.reviewed_by)
    print(_safe_json({"event_id": args.event_id,
                      "publication_status": withdrawn.publication_status.value}))
    return 0


def _list_events(args: argparse.Namespace, store: RadarStore) -> int:
    events = store.list_events(include_test_data=args.test_environment, limit=args.max_events)
    rows = [
        {
            "event_id": event.event_id,
            "external_id": event.external_id,
            "processing_status": event.processing_status,
            "publication_status": event.publication_status.value,
            "is_test_data": event.is_test_data,
        }
        for event in events if event.is_test_data == args.test_environment
    ]
    print(_safe_json({"events": rows}))
    return 0


def _export(args: argparse.Namespace, store: RadarStore, db: Path) -> int:
    if not _user_exists(db, args.user_id):
        raise CLIError("--user-id does not exist in --db")
    if args.output.exists():
        raise CLIError("--output already exists; choose a new private filename")
    matching = RadarMatchingService(store)
    rows: list[dict[str, Any]] = []
    seen_events: set[str] = set()
    for record in store.list_user_matches(
        args.user_id, include_test_data=args.test_environment
    ):
        if args.event_id and record.event_id not in args.event_id:
            continue
        if record.event_id not in seen_events:
            if len(seen_events) >= args.max_events:
                break
            seen_events.add(record.event_id)
        try:
            current = matching.get_current_match(
                record.event_id, args.user_id, record.policy_id,
                include_test_data=args.test_environment,
            )
        except Exception:
            current = None
        if current is None:
            continue
        rows.append({
            "event_id": current.event_id,
            "policy_id": current.policy_id,
            "match_status": current.match_status,
            "relevance_level": current.relevance_level,
            "matched_topics": current.matched_topics,
            "evidences": [
                {
                    "evidence_id": evidence.evidence_id,
                    "chunk_id": evidence.chunk_id,
                    "page_start": evidence.page_start,
                    "page_end": evidence.page_end,
                    "section_title": evidence.section_title,
                    "excerpt": evidence.excerpt,
                    "match_reason": evidence.match_reason,
                }
                for evidence in current.evidences
            ],
        })
    payload = _safe_json({"user_id": args.user_id, "results": rows}) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(args.output, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(payload)
    print(_safe_json({"output": str(args.output), "result_count": len(rows)}))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def common(name: str, *, test: bool = False, execute: bool = False) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        sub.add_argument("--db", type=Path, required=True,
                         help="existing, explicit Radar SQLite database")
        if test:
            sub.add_argument("--test-environment", action="store_true",
                             help="permit Mock only in an isolated development database")
        if execute:
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--execute", action="store_true",
                              help="perform writes; otherwise only preview")
            mode.add_argument("--dry-run", action="store_true",
                              help="explicitly preview without writes")
        return sub

    scan = common("scan", test=True, execute=True)
    scan.add_argument("--user-id", required=True)
    selection = scan.add_mutually_exclusive_group(required=True)
    selection.add_argument("--event-id", action="append", help="repeat for a finite explicit batch")
    selection.add_argument("--latest", action="store_true", help="select the latest eligible events")
    scan.add_argument("--max-events", type=int, default=1)
    scan.add_argument("--fake-llm", action="store_true", help="offline Mock fixture generator only")
    scan.add_argument("--fake-retrieval", action="store_true",
                      help="read real fixture chunks without Milvus or cloud reranker")
    scan.add_argument("--allow-real-llm", action="store_true")
    scan.add_argument("--max-llm-requests", type=int, default=0)
    scan.add_argument("--allow-real-retrieval", action="store_true")
    scan.add_argument("--allow-cloud-retrieval", action="store_true")

    prepare = common("prepare-event", test=True, execute=True)
    prepare.add_argument("--event-id", required=True)
    prepare.add_argument("--fake-llm", action="store_true")
    prepare.add_argument("--allow-real-llm", action="store_true")
    prepare.add_argument("--max-llm-requests", type=int, default=0)

    review = common("review-source", execute=True)
    review.add_argument("--event-id", required=True)
    review.add_argument("--source-id", required=True)
    review.add_argument("--verification-status", required=True,
                        choices=[status.value for status in RadarSourceVerificationStatus])
    review.add_argument("--reviewed-by", required=True)
    review.add_argument("--confirm-source-checked", action="store_true")

    publish = common("publish", execute=True)
    publish.add_argument("--event-id", required=True)
    publish.add_argument("--reviewed-by", required=True)
    publish.add_argument("--confirm-source-reviewed", action="store_true")
    publish.add_argument("--confirm-content-publishable", action="store_true")

    withdraw = common("withdraw", execute=True)
    withdraw.add_argument("--event-id", required=True)
    withdraw.add_argument("--reviewed-by", required=True)

    listing = common("list-events", test=True)
    listing.add_argument("--max-events", type=int, default=20)

    export = common("export", test=True)
    export.add_argument("--user-id", required=True)
    export.add_argument("--event-id", action="append")
    export.add_argument("--max-events", type=int, default=20)
    export.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if hasattr(args, "max_events") and not 1 <= args.max_events <= MAX_EVENTS:
        parser.error(f"--max-events must be between 1 and {MAX_EVENTS}")
    try:
        db = _existing_db(args.db, test_environment=getattr(args, "test_environment", False))
        store = RadarStore(db, environment=settings.app_env)
        if args.command == "scan":
            return _scan(args, store, db)
        if args.command == "prepare-event":
            return _prepare_event(args, store)
        if args.command == "review-source":
            return _review_source(args, store)
        if args.command == "publish":
            return _publish(args, store)
        if args.command == "withdraw":
            return _withdraw(args, store)
        if args.command == "list-events":
            return _list_events(args, store)
        if args.command == "export":
            return _export(args, store, db)
        parser.error("unsupported command")
    except CLIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Raw exception messages can contain event text or an SDK URL/key.
        print(f"Error: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
