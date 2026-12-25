"""Separate local-preview quotas; never create payment or membership rights."""
from contextlib import contextmanager
from datetime import datetime
import ipaddress
from pathlib import Path
import sqlite3
import time
from zoneinfo import ZoneInfo

from app.payments.gateway import PaymentError
from app.payments.membership_store import RadarQuotaExceeded


DAILY_LIMIT = 2
SHANGHAI = ZoneInfo("Asia/Shanghai")


def radar_preview_enabled(config) -> bool:
    if not config.radar_local_preview_enabled or config.app_env.strip().lower() != "development":
        return False
    host = config.api_host.strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class PreviewRadarQuota:
    def __init__(self, path: Path, *, clock=None):
        self.path = Path(path)
        self.clock = clock or time.time
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS radar_preview_usage(
                  job_id TEXT PRIMARY KEY, owner TEXT NOT NULL, shanghai_day TEXT NOT NULL,
                  state TEXT NOT NULL CHECK(state IN ('reserved','used','released')),
                  created_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS radar_preview_owner_day
                  ON radar_preview_usage(owner,shanghai_day,state);
            """)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _job_is_healthy(self, job_id, now):
        # A slow but live search can exceed ten minutes with configured provider
        # timeouts. Inspect only committed status/heartbeat, never write job data
        # while start() may already hold that database's write transaction.
        path = self.path.parent / "auth.sqlite3"
        if not path.is_file():
            return False
        try:
            db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.25)
            try:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_web_jobs' AND type='table'").fetchone():
                    return False
                row = db.execute("SELECT status,touched FROM radar_web_jobs WHERE id=?", (job_id,)).fetchone()
                return bool(row and row[0] == "running" and row[1] >= now-300)
            finally:
                db.close()
        except sqlite3.Error:
            # Unknown job state must not grant an extra search slot.
            return True

    def _expire(self, db, owner, now):
        rows = db.execute("""SELECT job_id FROM radar_preview_usage
          WHERE owner=? AND state='reserved' AND created_at<?""", (owner, now-600)).fetchall()
        for row in rows:
            if not self._job_is_healthy(row["job_id"], now):
                db.execute("UPDATE radar_preview_usage SET state='released' WHERE job_id=? AND state='reserved'",
                           (row["job_id"],))

    @staticmethod
    def _used(db, owner, day):
        return db.execute("""SELECT COUNT(*) FROM radar_preview_usage
          WHERE owner=? AND shanghai_day=? AND state!='released'""", (owner, day)).fetchone()[0]

    def state(self, owner):
        now = int(self.clock())
        day = datetime.fromtimestamp(now, SHANGHAI).date().isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, owner, now)
            used = self._used(db, owner, day)
        return {"radar_daily_limit": DAILY_LIMIT, "radar_used_today": used,
                "radar_remaining_today": max(0, DAILY_LIMIT-used)}

    def reserve(self, owner, job_id):
        now = int(self.clock())
        day = datetime.fromtimestamp(now, SHANGHAI).date().isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, owner, now)
            previous = db.execute("SELECT * FROM radar_preview_usage WHERE job_id=?", (job_id,)).fetchone()
            if previous:
                if previous["owner"] != owner:
                    raise PaymentError("搜索任务归属不一致")
                if previous["state"] == "released":
                    raise PaymentError("搜索机会已退回，请重新创建搜索")
                return
            if self._used(db, owner, day) >= DAILY_LIMIT:
                raise RadarQuotaExceeded()
            db.execute("INSERT INTO radar_preview_usage VALUES (?,?,?,'reserved',?)", (job_id, owner, day, now))

    def release(self, job_id):
        with self.connect() as db:
            db.execute("""UPDATE radar_preview_usage SET state='released'
              WHERE job_id=? AND state='reserved'""", (job_id,))

    def finish(self, job_id):
        with self.connect() as db:
            db.execute("""UPDATE radar_preview_usage SET state='used'
              WHERE job_id=? AND state='reserved'""", (job_id,))
