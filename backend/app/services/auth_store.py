"""Small SQLite identity store for phone sign-in and policy ownership.

The uploaded PDF remains in PolicyStorage. This database holds identity,
short-lived sign-in challenges, revocable sessions, and policy ownership.
PolicyHistoryStore adds exchanges in the same database so deleting ownership
also removes its history transactionally through a foreign key.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
import uuid

from app.config import settings
from app.services.rate_limits import Budget, QuotaStore
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


_OTP_TTL_SECONDS = 5 * 60
_OTP_RESEND_SECONDS = 60
_OTP_MAX_ATTEMPTS = 5
_OTP_PHONE_HOURLY_LIMIT = 5
_OTP_IP_HOURLY_LIMIT = 20
_SESSION_TTL_SECONDS = 30 * 24 * 60 * 60
_MOCK_PHONE = "00000000000"  # Invalid real phone; never available to SMS login.


@dataclass(frozen=True)
class AuthUser:
    id: str
    phone: str

    @property
    def is_mock(self) -> bool:
        return self.phone == _MOCK_PHONE


class AuthRateLimited(Exception):
    """A phone or source requested too many one-time codes."""


class AuthStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.quotas = QuotaStore(self.path.parent / "rate_limits.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    phone TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS otp_challenges (
                    phone TEXT PRIMARY KEY,
                    code_salt BLOB NOT NULL,
                    code_hash BLOB NOT NULL,
                    expires_at INTEGER NOT NULL,
                    attempts INTEGER NOT NULL,
                    requested_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS otp_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT NOT NULL,
                    source_ip TEXT NOT NULL,
                    requested_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_otp_requests_phone_time
                    ON otp_requests(phone, requested_at);
                CREATE INDEX IF NOT EXISTS idx_otp_requests_ip_time
                    ON otp_requests(source_ip, requested_at);
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE TABLE IF NOT EXISTS policy_owners (
                    policy_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_policy_owners_user ON policy_owners(user_id);
                CREATE TABLE IF NOT EXISTS password_credentials (
                    user_id TEXT PRIMARY KEY REFERENCES users(id), salt BLOB NOT NULL, digest BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS password_codes (
                    phone TEXT PRIMARY KEY, purpose TEXT NOT NULL, salt BLOB NOT NULL,
                    digest BLOB NOT NULL, expires_at INTEGER NOT NULL, attempts INTEGER NOT NULL,
                    requested_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS password_attempts (
                    phone TEXT NOT NULL, source_ip TEXT NOT NULL, attempted_at INTEGER NOT NULL
                );
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _hash_code(code: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", code.encode("ascii"), salt, 200_000)

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("ascii")).hexdigest()

    def reserve_code(self, phone: str, code: str, source_ip: str) -> None:
        """Persist a one-use code with durable phone/IP rate limits."""
        now = int(time.time())
        salt = secrets.token_bytes(16)
        code_hash = self._hash_code(code, salt)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM otp_requests WHERE requested_at <= ?", (now - 3600,))
            latest = db.execute(
                "SELECT requested_at FROM otp_challenges WHERE phone = ?", (phone,)
            ).fetchone()
            phone_count = db.execute(
                "SELECT COUNT(*) FROM otp_requests WHERE phone = ?", (phone,)
            ).fetchone()[0]
            ip_count = db.execute(
                "SELECT COUNT(*) FROM otp_requests WHERE source_ip = ?", (source_ip,)
            ).fetchone()[0]
            if (
                (latest and now - latest[0] < _OTP_RESEND_SECONDS)
                or phone_count >= _OTP_PHONE_HOURLY_LIMIT
                or ip_count >= _OTP_IP_HOURLY_LIMIT
            ):
                raise AuthRateLimited()
            self._reserve_sms_budget(source_ip)
            db.execute(
                """INSERT INTO otp_challenges
                   (phone, code_salt, code_hash, expires_at, attempts, requested_at)
                   VALUES (?, ?, ?, ?, 0, ?)
                   ON CONFLICT(phone) DO UPDATE SET
                     code_salt=excluded.code_salt, code_hash=excluded.code_hash,
                     expires_at=excluded.expires_at, attempts=0,
                     requested_at=excluded.requested_at""",
                (phone, salt, code_hash, now + _OTP_TTL_SECONDS, now),
            )
            db.execute(
                "INSERT INTO otp_requests(phone, source_ip, requested_at) VALUES (?, ?, ?)",
                (phone, source_ip, now),
            )

    def _reserve_sms_budget(self, source_ip: str) -> None:
        self.quotas.consume([
            Budget('sms:global:day', settings.sms_daily_limit, daily=True),
            Budget('sms:ip:ten:' + source_ip, settings.sms_ip_ten_minute_limit, seconds=600),
            Budget('sms:ip:day:' + source_ip, settings.sms_ip_daily_limit, daily=True),
        ])

    def reserve_upload(self, user_id: str, source_ip: str, files: int) -> None:
        self.quotas.consume([
            Budget('upload:ip:minute:' + source_ip, settings.upload_ip_minute_limit),
            Budget('upload:user:day:' + user_id, settings.upload_user_daily_limit, daily=True),
            Budget('upload:files:day:' + user_id, settings.upload_user_daily_files, units=files, daily=True),
        ])

    def discard_code(self, phone: str) -> None:
        """Do not leave a usable challenge after SMS delivery fails."""
        with self._connect() as db:
            db.execute("DELETE FROM otp_challenges WHERE phone = ?", (phone,))

    def reserve_password_code(self, phone: str, purpose: str, code: str, source_ip: str) -> None:
        now = int(time.time())
        salt = secrets.token_bytes(16)
        digest = self._hash_code(code, salt)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM otp_requests WHERE requested_at <= ?", (now - 3600,))
            last = db.execute("SELECT MAX(requested_at) FROM otp_requests WHERE phone=?", (phone,)).fetchone()
            phone_count = db.execute("SELECT COUNT(*) FROM otp_requests WHERE phone=?", (phone,)).fetchone()[0]
            ip_count = db.execute("SELECT COUNT(*) FROM otp_requests WHERE source_ip=?", (source_ip,)).fetchone()[0]
            if (last and last[0] is not None and now - last[0] < _OTP_RESEND_SECONDS) or phone_count >= _OTP_PHONE_HOURLY_LIMIT or ip_count >= _OTP_IP_HOURLY_LIMIT:
                raise AuthRateLimited()
            self._reserve_sms_budget(source_ip)
            db.execute("INSERT OR REPLACE INTO password_codes VALUES(?,?,?,?,?,?,?)",
                       (phone, purpose, salt, digest, now + _OTP_TTL_SECONDS, 0, now))
            db.execute("INSERT INTO otp_requests(phone,source_ip,requested_at) VALUES(?,?,?)", (phone,source_ip,now))

    def discard_password_code(self, phone: str, code: str) -> None:
        with self._connect() as db:
            row = db.execute("SELECT salt,digest FROM password_codes WHERE phone=?", (phone,)).fetchone()
            if row and hmac.compare_digest(self._hash_code(code, row[0]), row[1]):
                db.execute("DELETE FROM password_codes WHERE phone=?", (phone,))

    @staticmethod
    def _password_hash(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=16384, r=8, p=1, dklen=32)

    def set_password_with_code(self, phone: str, purpose: str, code: str, password: str) -> tuple[str, AuthUser] | None:
        now = int(time.time())
        new_salt = secrets.token_bytes(16)
        new_digest = self._password_hash(password, new_salt)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT purpose,salt,digest,expires_at,attempts FROM password_codes WHERE phone=?", (phone,)).fetchone()
            if not row or row[0] != purpose or row[3] <= now or row[4] >= _OTP_MAX_ATTEMPTS:
                return None
            if not hmac.compare_digest(self._hash_code(code, row[1]), row[2]):
                db.execute("UPDATE password_codes SET attempts=attempts+1 WHERE phone=?", (phone,))
                return None
            existing = db.execute("SELECT users.id,password_credentials.user_id FROM users LEFT JOIN password_credentials ON users.id=password_credentials.user_id WHERE users.phone=?", (phone,)).fetchone()
            if (purpose == 'register' and existing and existing[1]) or (purpose != 'register' and not existing):
                db.execute("DELETE FROM password_codes WHERE phone=?", (phone,))
                return None
            user = self._get_or_create_user(db, phone, now)
            db.execute("DELETE FROM password_codes WHERE phone=?", (phone,))
            db.execute("INSERT OR REPLACE INTO password_credentials VALUES(?,?,?)", (user.id,new_salt,new_digest))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user.id,))
            return self._create_session(db, user.id, now), user

    def password_login(self, phone: str, password: str, source_ip: str) -> tuple[str, AuthUser] | None:
        now = int(time.time())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM password_attempts WHERE attempted_at<=?", (now-900,))
            phone_count = db.execute("SELECT count(*) FROM password_attempts WHERE phone=?", (phone,)).fetchone()[0]
            ip_count = db.execute("SELECT count(*) FROM password_attempts WHERE source_ip=?", (source_ip,)).fetchone()[0]
            if phone_count >= 10 or ip_count >= 60:
                raise AuthRateLimited()
            db.execute("INSERT INTO password_attempts VALUES(?,?,?)", (phone,source_ip,now))
            row = db.execute("SELECT users.id,password_credentials.salt,password_credentials.digest FROM users JOIN password_credentials ON users.id=password_credentials.user_id WHERE users.phone=?", (phone,)).fetchone()
            salt = row[1] if row else b'\x00'*16
            digest = self._password_hash(password, salt)
            if not row or not hmac.compare_digest(digest,row[2]):
                return None
            db.execute("DELETE FROM password_attempts WHERE phone=?", (phone,))
            user = AuthUser(row[0], phone)
            return self._create_session(db, user.id, now), user

    def verify_and_create_session(self, phone: str, code: str) -> tuple[str, AuthUser] | None:
        """Consume a correct code exactly once and issue a revocable session."""
        now = int(time.time())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT code_salt, code_hash, expires_at, attempts FROM otp_challenges WHERE phone = ?",
                (phone,),
            ).fetchone()
            if row is None or row[2] <= now or row[3] >= _OTP_MAX_ATTEMPTS:
                return None
            if not hmac.compare_digest(self._hash_code(code, row[0]), row[1]):
                db.execute(
                    "UPDATE otp_challenges SET attempts = attempts + 1 WHERE phone = ?",
                    (phone,),
                )
                return None
            db.execute("DELETE FROM otp_challenges WHERE phone = ?", (phone,))
            user = self._get_or_create_user(db, phone, now)
            token = self._create_session(db, user.id, now)
            return token, user

    def create_mock_session(self) -> tuple[str, AuthUser]:
        now = int(time.time())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = self._get_or_create_user(db, _MOCK_PHONE, now)
            return self._create_session(db, user.id, now), user

    @staticmethod
    def _get_or_create_user(db: sqlite3.Connection, phone: str, now: int) -> AuthUser:
        row = db.execute("SELECT id, phone FROM users WHERE phone = ?", (phone,)).fetchone()
        if row is None:
            user_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO users(id, phone, created_at) VALUES (?, ?, ?)",
                (user_id, phone, now),
            )
            return AuthUser(id=user_id, phone=phone)
        return AuthUser(id=row[0], phone=row[1])

    def _create_session(self, db: sqlite3.Connection, user_id: str, now: int) -> str:
        token = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (self._hash_token(token), user_id, now + _SESSION_TTL_SECONDS),
        )
        return token

    def user_for_token(self, token: str) -> AuthUser | None:
        with self._connect() as db:
            row = db.execute(
                """SELECT users.id, users.phone FROM sessions
                   JOIN users ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
                (self._hash_token(token), int(time.time())),
            ).fetchone()
        return AuthUser(id=row[0], phone=row[1]) if row else None

    def revoke_token(self, token: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (self._hash_token(token),))

    def bind_policy(self, policy_id: str, user_id: str) -> None:
        """New uploads are invisible until ownership has been persisted."""
        with self._connect() as db:
            db.execute(
                "INSERT INTO policy_owners(policy_id, user_id, created_at) VALUES (?, ?, ?)",
                (policy_id, user_id, int(time.time())),
            )

    def owns_policy(self, policy_id: str, user_id: str) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM policy_owners WHERE policy_id = ? AND user_id = ?",
                (policy_id, user_id),
            ).fetchone()
        return row is not None

    def owned_policy_ids(self, user_id: str) -> set[str]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT policy_id FROM policy_owners WHERE user_id = ?", (user_id,)
            ).fetchall()
        return {row[0] for row in rows}

    def unbind_policy(self, policy_id: str, user_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM policy_owners WHERE policy_id = ? AND user_id = ?",
                (policy_id, user_id),
            )
