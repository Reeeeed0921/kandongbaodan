#!/usr/bin/env python3
"""Import local Radar event JSON into an explicitly selected SQLite database.

Accepted input: one RadarEventInput object, a list of objects, or
``{"events": [...]}``. Each event is validated and stored independently so
the summary can identify individual failures. RadarStore owns the transaction
that makes an event and all of its sources atomic.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

from pydantic import ValidationError

# Make ``python scripts/radar_import.py ...`` work from any current directory.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.schemas.radar import RadarEventInput  # noqa: E402
from app.services.radar_store import RadarConflictError, RadarStore  # noqa: E402


def _events_from_json(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if "events" not in value:
            return [value]
        if isinstance(value["events"], list):
            return value["events"]
        raise ValueError("'events' must be a JSON array")
    raise ValueError("JSON root must be an event object or an array of events")


def _same_database(left: Path, right: Path) -> bool:
    """Recognize the configured auth DB through relative paths and symlinks."""
    if left.resolve() == right.resolve():
        return True
    if left.exists() and right.exists():
        return os.path.samefile(left, right)
    return False


def _test_data_error(db_path: Path, allow_test_data: bool) -> str | None:
    if not allow_test_data:
        return "test data requires the explicit --allow-test-data flag"
    if settings.app_env != "development":
        return "test data is permitted only when APP_ENV=development"
    auth_db = settings.data_dir / "auth.sqlite3"
    try:
        if _same_database(db_path, auth_db):
            return "test data cannot be imported into DATA_DIR/auth.sqlite3; choose an isolated --db"
    except (OSError, RuntimeError) as exc:
        return f"could not verify that --db is isolated from DATA_DIR/auth.sqlite3: {exc}"
    # A repeat import may reuse the isolated Radar mock DB created earlier.
    # Never add mock events to an existing database carrying user accounts,
    # policy ownership, or real Radar events, even if APP_ENV says development.
    if db_path.exists():
        try:
            with sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )}
                if "radar_events" not in tables:
                    return "existing --db is not an isolated Radar mock database"
                for table in ("users", "policy_owners"):
                    if table in tables and db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                        return "existing --db contains user or policy data"
                if db.execute(
                    "SELECT 1 FROM radar_events WHERE is_test_data=0 LIMIT 1"
                ).fetchone():
                    return "existing --db contains real Radar events"
        except (OSError, sqlite3.DatabaseError) as exc:
            return f"could not verify --db as an isolated Radar mock database: {type(exc).__name__}"
    return None


def _real_data_error(db_path: Path) -> str | None:
    """Keep real events out of an isolated database already holding Mock."""
    if not db_path.exists():
        return None
    try:
        with sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True) as db:
            has_events = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='radar_events'"
            ).fetchone()
            if has_events and db.execute(
                "SELECT 1 FROM radar_events WHERE is_test_data=1 LIMIT 1"
            ).fetchone():
                return "real events cannot be imported into an existing Radar mock database"
    except (OSError, sqlite3.DatabaseError) as exc:
        return f"could not verify --db before real event import: {type(exc).__name__}"
    return None


def _validation_reason(exc: ValidationError) -> str:
    # Pydantic's default exception text can echo the full input. Report only
    # field paths and concise messages, never the event content.
    parts = []
    for issue in exc.errors(include_input=False):
        location = ".".join(str(part) for part in issue["loc"]) or "event"
        parts.append(f"{location}: {issue['msg']}")
    return "; ".join(parts)


def _print_totals(imported: int, skipped: int, failed: int) -> None:
    print(f"imported={imported} skipped={skipped} failed={failed}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="local JSON file containing Radar event(s)")
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="explicit SQLite destination (required; no implicit auth database)",
    )
    parser.add_argument(
        "--allow-test-data",
        action="store_true",
        help="permit mock events only in development and only in an isolated database",
    )
    args = parser.parse_args(argv)

    try:
        with args.input.open("r", encoding="utf-8") as handle:
            events = _events_from_json(json.load(handle))
        if not events:
            raise ValueError("JSON file contains no events")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        _print_totals(0, 0, 1)
        return 2

    imported = skipped = failed = 0
    store: RadarStore | None = None
    for index, raw_event in enumerate(events, start=1):
        label = f"event {index}"
        try:
            event = RadarEventInput.model_validate(raw_event)
        except ValidationError as exc:
            failed += 1
            print(f"{label}: validation failed: {_validation_reason(exc)}", file=sys.stderr)
            continue

        if event.is_test_data:
            reason = _test_data_error(args.db, args.allow_test_data)
            if reason is not None:
                failed += 1
                print(f"{label}: {reason}", file=sys.stderr)
                continue
        else:
            reason = _real_data_error(args.db)
            if reason is not None:
                failed += 1
                print(f"{label}: {reason}", file=sys.stderr)
                continue

        try:
            if store is None:
                store = RadarStore(args.db, environment=settings.app_env)
            _, created = store.import_event(event)
        except RadarConflictError:
            failed += 1
            print(f"{label}: Conflicting external_id (existing content differs)", file=sys.stderr)
            continue
        except Exception as exc:
            failed += 1
            # Never echo an exception's untrusted event fields into logs.
            print(f"{label}: {type(exc).__name__}: import failed", file=sys.stderr)
            continue
        if created:
            imported += 1
        else:
            skipped += 1

    _print_totals(imported, skipped, failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
