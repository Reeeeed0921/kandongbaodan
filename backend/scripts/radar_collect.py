#!/usr/bin/env python3
"""Collect public insurance events using DeepSeek Search/Fetch; default is a plan."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.llm.radar_discovery import DeepSeekArticleClassifier
from app.services.radar_store import RadarStore
from app.services.radar_upstream import DiscoveryInbox, QUERIES, RadarUpstream
from app.services.radar_web import DeepSeekWeb, RequestBudget, UpstreamError


def bounded(low: int, high: int):
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return number
    return parse


def reject_mock_database(path: Path) -> None:
    if not path.exists():
        return
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_events'").fetchone()
        if exists and db.execute("SELECT 1 FROM radar_events WHERE is_test_data=1 LIMIT 1").fetchone():
            raise UpstreamError("cannot_collect_into_mock_database")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="explicit Radar database; use DATA_DIR/auth.sqlite3 for the app")
    parser.add_argument("--execute", action="store_true", help="allow bounded API calls and inbox/event writes")
    parser.add_argument("--category", action="append", choices=list(QUERIES), help="repeatable; defaults to all six")
    parser.add_argument("--query", action="append", help="public event search, replaces category queries; never include private policy data")
    parser.add_argument("--lookback-days", type=bounded(1, 365), default=7)
    parser.add_argument("--count", type=bounded(1, 20), default=5, help="results per query")
    parser.add_argument("--max-articles", type=bounded(1, 50), default=10)
    parser.add_argument("--max-llm-requests", type=bounded(1, 100), default=20)
    parser.add_argument("--skip-analysis", action="store_true", help="classify/import only; leave R2 analysis pending")
    parser.add_argument("--resume", action="store_true", help="process existing inbox without Search")
    args = parser.parse_args(argv)
    if args.resume and (args.query or args.category):
        parser.error("--resume cannot be combined with --query or --category")
    if args.query and args.category:
        parser.error("choose --query or --category")
    since = (datetime.now(timezone.utc) - timedelta(days=args.lookback_days)).date().isoformat()
    queries = [] if args.resume else list(dict.fromkeys(
        args.query or [f"{QUERIES[category]} after:{since}" for category in (args.category or QUERIES)]
    ))
    if len(queries) > 6 or any(not 1 <= len(q.strip()) <= 128 for q in queries):
        parser.error("at most six nonempty queries, each at most 128 characters")
    limits = {"search": len(queries), "fetch": args.max_articles, "llm": args.max_llm_requests}
    if not args.execute:
        print(json.dumps({
            "mode": "plan", "queries": queries, "request_limits": limits,
            "max_articles": args.max_articles, "analyze": not args.skip_analysis,
            "publication": "pending_review", "network_calls": 0,
        }, ensure_ascii=False, indent=2))
        return 0
    try:
        path = args.db.expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as cleanup:
            # One collector per DB, including external scheduler invocations.
            fd = os.open(str(path) + ".collect.lock", os.O_CREAT | os.O_RDWR, 0o600)
            lock = cleanup.enter_context(os.fdopen(fd, "w"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise UpstreamError("collector_already_running") from None
            reject_mock_database(path)
            budget = RequestBudget(limits)
            # Configuration fails before modifying the database or calling providers.
            web = DeepSeekWeb(settings, budget)
            cleanup.callback(web.close)
            classifier = DeepSeekArticleClassifier(settings, budget)
            cleanup.callback(classifier.close)
            store = RadarStore(path, environment=settings.app_env)
            inbox = DiscoveryInbox(path)
            service = RadarUpstream(settings, store, inbox, web, classifier, budget)
            cleanup.callback(service.close)
            report = service.run(queries, count=args.count, max_articles=args.max_articles, analyze=not args.skip_analysis)
            report["publication"] = "pending_review"
            print(json.dumps(report, ensure_ascii=False, indent=2))
            failures = any("error" in item or item.get("status") == "conflict"
                           for group in ("queries", "articles") for item in report[group])
            return 1 if failures else 0
    except UpstreamError as exc:
        print(json.dumps({"error": exc.code}), file=sys.stderr)
        return 2
    except Exception:
        print('{"error":"collector_initialization_or_storage_failed"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
