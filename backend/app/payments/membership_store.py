"""Membership and quota ledger; all decisions use the verified payment database."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.payments.gateway import PaymentError

MEMBERSHIP_SECONDS = 30 * 86400
ANALYSIS_TOTAL = 3
RADAR_DAILY_LIMIT = 2
SHANGHAI = ZoneInfo('Asia/Shanghai')


class MembershipAnalysisAvailable(PaymentError):
    def __init__(self):
        super().__init__('当前保单可使用会员权益，请刷新分析状态')


class MembershipRequired(PaymentError):
    def __init__(self):
        super().__init__('您还不是会员，没有搜索机会')


class RadarQuotaExceeded(PaymentError):
    def __init__(self):
        super().__init__('今日搜索机会已用完，请明天再试')


class MembershipLedger:
    @staticmethod
    def initialize_membership(db):
        db.executescript('''
        CREATE TABLE IF NOT EXISTS membership_terms(
          order_id TEXT PRIMARY KEY, owner TEXT NOT NULL, app_id TEXT NOT NULL,
          environment TEXT NOT NULL, starts_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
          analysis_total INTEGER NOT NULL DEFAULT 3, revoked_at INTEGER);
        CREATE INDEX IF NOT EXISTS membership_owner ON membership_terms(owner,app_id,environment,expires_at);
        CREATE TABLE IF NOT EXISTS membership_policy_grants(
          owner TEXT NOT NULL, policy_id TEXT NOT NULL, app_id TEXT NOT NULL,
          environment TEXT NOT NULL, membership_order_id TEXT NOT NULL, created_at INTEGER NOT NULL,
          PRIMARY KEY(owner,policy_id,app_id,environment));
        CREATE TABLE IF NOT EXISTS membership_radar_usage(
          job_id TEXT PRIMARY KEY, owner TEXT NOT NULL, app_id TEXT NOT NULL,
          environment TEXT NOT NULL, shanghai_day TEXT NOT NULL, membership_order_id TEXT NOT NULL,
          state TEXT NOT NULL CHECK(state IN ('reserved','used','released')), created_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS membership_radar_day ON membership_radar_usage(owner,app_id,environment,shanghai_day,state);
        ''')

    @staticmethod
    def _active_member(db, owner, app_id, environment, now):
        return db.execute('''SELECT m.* FROM membership_terms m
          JOIN payment_orders o ON o.id=m.order_id JOIN payment_receipts r ON r.order_id=o.id
          WHERE m.owner=? AND m.app_id=? AND m.environment=? AND m.revoked_at IS NULL
            AND m.starts_at<=? AND m.expires_at>? AND o.status='PAID' AND o.membership_purchase=1
            AND o.owner=m.owner AND o.app_id=m.app_id AND o.environment=m.environment
          ORDER BY m.expires_at DESC LIMIT 1''', (owner,app_id,environment,now,now)).fetchone()

    @staticmethod
    def _remaining_analyses(db, term):
        used = db.execute('SELECT COUNT(*) FROM membership_policy_grants WHERE membership_order_id=?',
                          (term['order_id'],)).fetchone()[0]
        return max(0, term['analysis_total'] - used)

    @staticmethod
    def _expire_radar_reservations(db, now):
        db.execute("UPDATE membership_radar_usage SET state='released' WHERE state='reserved' AND created_at<?", (now-600,))

    def membership_state(self, owner, app_id, environment):
        now = int(self.clock())
        today = datetime.fromtimestamp(now, SHANGHAI).date().isoformat()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._expire_radar_reservations(db, now)
            active = self._active_member(db, owner, app_id, environment, now)
            term = active or db.execute('''SELECT * FROM membership_terms WHERE owner=? AND app_id=?
              AND environment=? ORDER BY expires_at DESC LIMIT 1''', (owner,app_id,environment)).fetchone()
            used = db.execute('''SELECT COUNT(*) FROM membership_radar_usage WHERE owner=? AND app_id=?
              AND environment=? AND shanghai_day=? AND state!='released' ''', (owner,app_id,environment,today)).fetchone()[0]
            remaining = self._remaining_analyses(db, active) if active else 0
        return {'active': bool(active), 'expires_at': datetime.fromtimestamp(term['expires_at'], timezone.utc).isoformat() if term else None,
                'analysis_remaining': remaining, 'analysis_total': ANALYSIS_TOTAL,
                'radar_daily_limit': RADAR_DAILY_LIMIT, 'radar_used_today': used,
                'radar_remaining_today': max(0,RADAR_DAILY_LIMIT-used) if active else 0}

    def membership_order(self, owner, app_id, environment):
        with self.connect() as db:
            row = db.execute('''SELECT * FROM payment_orders WHERE owner=? AND app_id=? AND environment=?
              AND membership_purchase=1 ORDER BY created_at DESC,rowid DESC LIMIT 1''',
              (owner,app_id,environment)).fetchone()
            return dict(row) if row else None

    def analysis_access(self, owner, policy_id, app_id, environment, *, consume=False):
        """An existing paid grant always wins; only a new policy spends a credit."""
        now = int(self.clock())
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE' if consume else 'BEGIN')
            standalone = db.execute('''SELECT e.order_id FROM policy_analysis_entitlements e
              JOIN payment_orders o ON o.id=e.order_id JOIN payment_receipts r ON r.order_id=o.id
              WHERE e.owner=? AND e.policy_id=? AND e.app_id=? AND e.environment=? AND e.revoked_at IS NULL
                AND o.status='PAID' AND o.analysis_purchase=1 AND o.owner=e.owner AND o.policy_id=e.policy_id
                AND o.app_id=e.app_id AND o.environment=e.environment''', (owner,policy_id,app_id,environment)).fetchall()
            if standalone:
                if consume:
                    db.executemany('UPDATE policy_analysis_entitlements SET started_at=COALESCE(started_at,?) WHERE order_id=?',
                                   [(now,row['order_id']) for row in standalone])
                return True
            existing = db.execute('''SELECT g.policy_id FROM membership_policy_grants g
              JOIN membership_terms m ON m.order_id=g.membership_order_id
              JOIN payment_orders o ON o.id=m.order_id JOIN payment_receipts r ON r.order_id=o.id
              WHERE g.owner=? AND g.policy_id=? AND g.app_id=? AND g.environment=?
                AND m.owner=g.owner AND m.app_id=g.app_id AND m.environment=g.environment
                AND o.owner=g.owner AND o.app_id=g.app_id AND o.environment=g.environment
                AND o.membership_purchase=1 AND o.status='PAID' ''', (owner,policy_id,app_id,environment)).fetchone()
            if existing:
                # The analysis started during membership; retries remain valid after expiry/refund.
                return True
            term = self._active_member(db, owner, app_id, environment, now)
            if not term or self._remaining_analyses(db, term) <= 0:
                return False
            if consume:
                db.execute('INSERT INTO membership_policy_grants VALUES (?,?,?,?,?,?)',
                           (owner,policy_id,app_id,environment,term['order_id'],now))
            return True

    def reserve_radar(self, owner, job_id, app_id, environment):
        now = int(self.clock())
        today = datetime.fromtimestamp(now, SHANGHAI).date().isoformat()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._expire_radar_reservations(db, now)
            prior = db.execute('SELECT * FROM membership_radar_usage WHERE job_id=?', (job_id,)).fetchone()
            if prior:
                if (prior['owner'],prior['app_id'],prior['environment']) != (owner,app_id,environment):
                    raise PaymentError('搜索任务归属不一致')
                if prior['state'] == 'released':
                    raise PaymentError('搜索机会已退回，请重新创建搜索')
                return
            term = self._active_member(db, owner, app_id, environment, now)
            if not term:
                raise MembershipRequired()
            used = db.execute('''SELECT COUNT(*) FROM membership_radar_usage WHERE owner=? AND app_id=?
              AND environment=? AND shanghai_day=? AND state!='released' ''', (owner,app_id,environment,today)).fetchone()[0]
            if used >= RADAR_DAILY_LIMIT:
                raise RadarQuotaExceeded()
            db.execute('INSERT INTO membership_radar_usage VALUES (?,?,?,?,?,?,?,?)',
                       (job_id,owner,app_id,environment,today,term['order_id'],'reserved',now))

    def release_radar(self, job_id):
        with self.connect() as db:
            db.execute("UPDATE membership_radar_usage SET state='released' WHERE job_id=? AND state='reserved'", (job_id,))

    def finish_radar(self, job_id):
        with self.connect() as db:
            db.execute("UPDATE membership_radar_usage SET state='used' WHERE job_id=? AND state='reserved'", (job_id,))
