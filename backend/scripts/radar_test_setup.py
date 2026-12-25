#!/usr/bin/env python3
"""Prepare one disposable, offline Radar user and synthetic policy.

Run only after importing test_data/radar/events.json into a separate
development DATA_DIR. The PDF is parsed and chunked by existing services;
``ready`` is set solely for Fake Retrieval, without a Milvus index.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.services.auth_store import AuthStore  # noqa: E402
from app.services.document_chunker import DocumentChunkerService  # noqa: E402
from app.services.document_parser import DocumentParserService  # noqa: E402
from app.services.policy_ingestion import write_status  # noqa: E402
from scripts.radar_scan import _existing_db  # noqa: E402


POLICY_ID = "radar_synthetic_policy_001"
SOURCE = Path(__file__).resolve().parent.parent / "test_data/radar/synthetic_critical_illness_policy.pdf"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--phone", default="13800138000", help="disposable test account only")
    args = parser.parse_args()
    try:
        db = _existing_db(args.db, test_environment=True)
        with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as connection:
            if connection.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise ValueError("Test database already contains users")
            if connection.execute("SELECT 1 FROM policy_owners LIMIT 1").fetchone():
                raise ValueError("Test database already contains policies")
            if not connection.execute("SELECT 1 FROM radar_events WHERE is_test_data=1 LIMIT 1").fetchone():
                raise ValueError("Import synthetic events before setup")
        target = settings.uploads_dir / POLICY_ID / "original.pdf"
        parsed_dir = settings.parsed_dir / POLICY_ID
        token_path = settings.data_dir / "radar_test_token.txt"
        if target.exists() or parsed_dir.exists() or token_path.exists():
            raise ValueError("Test fixture already exists; use a fresh separate DATA_DIR")
        if not SOURCE.is_file():
            raise ValueError("Synthetic PDF is missing")
        target.parent.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(SOURCE, target)
        parsed = DocumentParserService().parse_policy(POLICY_ID)
        if parsed.needs_ocr or parsed.page_count != 2:
            raise ValueError("Synthetic PDF did not parse as expected")
        # Shorter deterministic windows expose both PDF pages to the offline
        # evidence test while preserving the existing chunker implementation.
        chunks = DocumentChunkerService(chunk_size=320, chunk_overlap=40).chunk_policy(POLICY_ID)
        if chunks.chunk_count == 0:
            raise ValueError("Synthetic PDF produced no chunks")

        auth = AuthStore(db)
        auth.reserve_code(args.phone, "123456", "127.0.0.1")
        session = auth.verify_and_create_session(args.phone, "123456")
        if session is None:
            raise ValueError("Could not create disposable test session")
        token, user = session
        auth.bind_policy(POLICY_ID, user.id)
        # The offline CLI reads these persisted chunks; no Milvus index is
        # created here. A real retrieval smoke must run normal ingestion.
        write_status(POLICY_ID, "ready", "ready")
        descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        print(f"db={db}")
        print(f"user_id={user.id}")
        print(f"policy_id={POLICY_ID}")
        print(f"parsed_pages={parsed.page_count} chunks={chunks.chunk_count}")
        print(f"test_token_file={token_path}")
        print("retrieval=fake_only; Milvus index was not created")
        return 0
    except Exception as exc:
        print(f"Setup failed: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
