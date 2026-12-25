"""Durable, atomic request budgets shared by processes on this server."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import sqlite3
import time


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = max(1, retry_after)
        super().__init__('请求过于频繁或今日额度已用完，请稍后再试')


@dataclass(frozen=True)
class Budget:
    key: str
    limit: int
    seconds: int = 60
    units: int = 1
    daily: bool = False


class QuotaStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=10) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS quota_events (
                    key TEXT NOT NULL, at REAL NOT NULL, units INTEGER NOT NULL,
                    expires REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS quota_key_time ON quota_events(key, at);
                CREATE INDEX IF NOT EXISTS quota_expiry ON quota_events(expires);
            ''')

    def consume(self, budgets: list[Budget], now: float | None = None):
        now = time.time() if now is None else now
        today = datetime.fromtimestamp(now, ZoneInfo('Asia/Shanghai')).replace(hour=0, minute=0, second=0, microsecond=0)
        midnight = (today + timedelta(days=1)).timestamp()
        # BEGIN IMMEDIATE makes the check and reservation one indivisible action.
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM quota_events WHERE expires <= ?', (now,))
            inserts = []
            waits = []
            for rule in budgets:
                start = today.timestamp() if rule.daily else now - rule.seconds
                rows = db.execute('SELECT at, units FROM quota_events WHERE key=? AND at>? ORDER BY at',
                                  (rule.key, start - 0.000001 if rule.daily else start)).fetchall()
                used = sum(row[1] for row in rows)
                if used + rule.units > rule.limit:
                    retry_at = midnight if rule.daily else now + rule.seconds
                    if not rule.daily:
                        for at, units in rows:
                            used -= units
                            if used + rule.units <= rule.limit:
                                retry_at = at + rule.seconds
                                break
                    waits.append(int(retry_at - now) + 1)
                inserts.append((rule.key, now, rule.units, midnight if rule.daily else now + rule.seconds))
            if waits:
                raise RateLimited(max(waits))
            db.executemany('INSERT INTO quota_events VALUES (?,?,?,?)', inserts)
