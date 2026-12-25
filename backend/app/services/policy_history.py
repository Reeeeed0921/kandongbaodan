"""SQLite history colocated with ownership for transactional deletion/access.

AuthStore initializes users and policy_owners first. Their ownership deletion
cascades to this table, even when a model request finishes during deletion.
"""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.schemas.answer import PolicyAskResponse
from app.schemas.claim import ClaimVerificationResponse
from app.schemas.policy_history import AskHistoryRecord, ClaimHistoryRecord, PolicyHistoryPage


class HistoryPolicyNotFound(Exception):
    """The policy no longer belongs to the requesting user."""


class PolicyHistoryStore:
    def __init__(self, auth_db_path: Path) -> None:
        self.path = Path(auth_db_path)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS policy_exchanges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    policy_id TEXT NOT NULL REFERENCES policy_owners(policy_id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK(kind IN ('ask', 'verify_claim')),
                    question TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_policy_exchanges_user_policy_id
                    ON policy_exchanges(user_id, policy_id, id DESC);
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def save(self, user_id: str, response: PolicyAskResponse | ClaimVerificationResponse) -> int:
        if isinstance(response, PolicyAskResponse):
            kind, question = "ask", response.query
        else:
            kind, question = "verify_claim", response.claim
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            # Ownership is checked atomically with the insert, after generation.
            cursor = db.execute("""
                INSERT INTO policy_exchanges
                    (policy_id, user_id, kind, question, response_json, created_at)
                SELECT policy_id, user_id, ?, ?, ?, ? FROM policy_owners
                WHERE policy_id = ? AND user_id = ?
            """, (kind, question, response.model_dump_json(), created_at, response.policy_id, user_id))
            if cursor.rowcount != 1:
                raise HistoryPolicyNotFound()
            record_id = int(cursor.lastrowid)
        # The transaction has committed before the API returns success.
        return record_id

    def list_page(self, user_id: str, policy_id: str, *, limit: int = 50,
                  before_id: int | None = None) -> PolicyHistoryPage:
        if not 1 <= limit <= 100 or (before_id is not None and before_id < 1):
            raise ValueError("Invalid history pagination")
        with self._connect() as db:
            db.execute("BEGIN")
            owner = db.execute(
                "SELECT 1 FROM policy_owners WHERE policy_id = ? AND user_id = ?",
                (policy_id, user_id),
            ).fetchone()
            if owner is None:
                raise HistoryPolicyNotFound()
            sql = """SELECT id, kind, question, response_json, created_at
                     FROM policy_exchanges WHERE policy_id = ? AND user_id = ?"""
            args = [policy_id, user_id]
            if before_id is not None:
                sql += " AND id < ?"
                args.append(before_id)
            sql += " ORDER BY id DESC LIMIT ?"
            args.append(limit + 1)
            rows = db.execute(sql, args).fetchall()
        items = []
        for record_id, kind, question, payload, created_at in rows[:limit]:
            if kind == "ask":
                response = PolicyAskResponse.model_validate_json(payload)
                record_type = AskHistoryRecord
                saved_question = response.query
            else:
                response = ClaimVerificationResponse.model_validate_json(payload)
                record_type = ClaimHistoryRecord
                saved_question = response.claim
            if response.policy_id != policy_id or saved_question != question:
                raise ValueError("History payload identity mismatch")
            items.append(record_type(id=record_id, question=question,
                                     created_at=created_at, response=response))
        return PolicyHistoryPage(
            policy_id=policy_id, items=items,
            next_before_id=items[-1].id if len(rows) > limit else None,
        )
