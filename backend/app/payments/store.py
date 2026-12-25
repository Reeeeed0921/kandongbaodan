"""SQLite payment ledger. Each business change is committed atomically."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from decimal import Decimal
from pathlib import Path

from app.payments.gateway import PaymentError
from app.payments.membership_store import MembershipLedger, MEMBERSHIP_SECONDS, MembershipAnalysisAvailable


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class PaymentStore(MembershipLedger):
    def __init__(self, path: Path, *, clock=None):
        self.clock = clock or time.time
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS payment_orders(
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, app_id TEXT NOT NULL,
              environment TEXT NOT NULL, sku TEXT NOT NULL, subject TEXT NOT NULL,
              amount TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING_PAYMENT',
              trade_no TEXT, checkout_hash TEXT UNIQUE NOT NULL,
              idempotency_key TEXT NOT NULL, created_at INTEGER NOT NULL,
              next_query_at INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
              UNIQUE(owner,idempotency_key));
            CREATE TABLE IF NOT EXISTS payment_events(
              event_key TEXT PRIMARY KEY, order_id TEXT NOT NULL, trade_no TEXT NOT NULL,
              event_type TEXT NOT NULL, created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS payment_receipts(
              order_id TEXT PRIMARY KEY, trade_no TEXT NOT NULL, created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS payment_refunds(
              id TEXT PRIMARY KEY, order_id TEXT NOT NULL, amount TEXT NOT NULL,
              reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PROCESSING',
              created_at INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS policy_analysis_entitlements(
              order_id TEXT PRIMARY KEY, owner TEXT NOT NULL, policy_id TEXT NOT NULL,
              app_id TEXT NOT NULL, environment TEXT NOT NULL,
              granted_at INTEGER NOT NULL, started_at INTEGER, revoked_at INTEGER);
            CREATE INDEX IF NOT EXISTS analysis_entitlement_owner
              ON policy_analysis_entitlements(owner,policy_id,app_id,environment);
            CREATE INDEX IF NOT EXISTS payment_pending ON payment_orders(status,next_query_at);
            """)
            self.initialize_membership(db)
            columns = {row[1] for row in db.execute("PRAGMA table_info(payment_orders)")}
            if "policy_id" not in columns:
                db.execute("ALTER TABLE payment_orders ADD COLUMN policy_id TEXT")
            if "analysis_purchase" not in columns:
                db.execute("ALTER TABLE payment_orders ADD COLUMN analysis_purchase INTEGER NOT NULL DEFAULT 0")
            if "membership_purchase" not in columns:
                db.execute("ALTER TABLE payment_orders ADD COLUMN membership_purchase INTEGER NOT NULL DEFAULT 0")
            if "checkout_channel" not in columns:
                db.execute("ALTER TABLE payment_orders ADD COLUMN checkout_channel TEXT NOT NULL DEFAULT 'desktop'")
        path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def create(self, owner: str, app_id: str, environment: str, sku: str,
               subject: str, amount: str, key: str, policy_id: str | None = None,
               analysis_purchase: bool = False, membership_purchase: bool = False,
               checkout_channel: str = 'desktop') -> tuple[dict, str | None]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM payment_orders WHERE owner=? AND idempotency_key=?",
                             (owner, key)).fetchone()
            if row:
                order = dict(row)
                if order['checkout_channel'] != checkout_channel and order['status'] not in {'PAID', 'CLOSED'}:
                    raise PaymentError('请先处理另一设备上的待付款订单')
                if (order["sku"], order["amount"], order["app_id"], order["environment"], order["policy_id"], bool(order["analysis_purchase"]), bool(order["membership_purchase"])) != (
                        sku, amount, app_id, environment, policy_id, analysis_purchase, membership_purchase):
                    raise PaymentError("同一请求编号不能用于不同订单内容")
                return order, None
            if membership_purchase:
                if self._active_member(db, owner, app_id, environment, int(self.clock())):
                    raise PaymentError("您已是会员，暂不支持重复购买")
                pending_member = db.execute("""SELECT * FROM payment_orders WHERE owner=? AND app_id=? AND environment=?
                  AND membership_purchase=1 AND status IN ('PENDING_PAYMENT','UNKNOWN') ORDER BY created_at DESC LIMIT 1""",
                  (owner,app_id,environment)).fetchone()
                if pending_member:
                    if pending_member['checkout_channel'] != checkout_channel:
                        raise PaymentError('请先处理另一设备上的待付款订单')
                    return dict(pending_member), None
            if analysis_purchase and policy_id:
                # Payment confirmation and checkout creation serialize in this same
                # transaction: a racing notify can never create a second charge.
                authorized = db.execute("""SELECT o.* FROM payment_orders o
                  JOIN policy_analysis_entitlements e ON e.order_id=o.id
                  JOIN payment_receipts r ON r.order_id=o.id
                  WHERE e.owner=? AND e.policy_id=? AND e.app_id=? AND e.environment=?
                    AND e.revoked_at IS NULL AND o.status='PAID' AND o.analysis_purchase=1
                    AND o.owner=e.owner AND o.policy_id=e.policy_id
                    AND o.app_id=e.app_id AND o.environment=e.environment
                  ORDER BY o.created_at DESC, o.rowid DESC LIMIT 1""",
                  (owner,policy_id,app_id,environment)).fetchone()
                if authorized:
                    return dict(authorized), None
                member_grant = db.execute('''SELECT 1 FROM membership_policy_grants
                  WHERE owner=? AND policy_id=? AND app_id=? AND environment=?''',
                  (owner,policy_id,app_id,environment)).fetchone()
                member = self._active_member(db, owner, app_id, environment, int(self.clock()))
                if member_grant or (member and self._remaining_analyses(db, member) > 0):
                    raise MembershipAnalysisAvailable()
            # Serialize simultaneous requests with different client request
            # keys, so both browser tabs still reuse one unsettled order.
            opened = db.execute("""SELECT * FROM payment_orders WHERE owner=? AND sku=?
              AND app_id=? AND environment=? AND policy_id IS ? AND status IN ('PENDING_PAYMENT','UNKNOWN')
              ORDER BY created_at DESC LIMIT 1""", (owner, sku, app_id, environment, policy_id)).fetchone()
            if opened:
                if opened['checkout_channel'] != checkout_channel:
                    raise PaymentError('请先处理另一设备上的待付款订单')
                return dict(opened), None
            token = secrets.token_urlsafe(32)
            order_id = "KDBD" + secrets.token_hex(16)
            db.execute("""INSERT INTO payment_orders
              (id,owner,app_id,environment,sku,subject,amount,checkout_hash,idempotency_key,created_at,policy_id,analysis_purchase,membership_purchase,checkout_channel)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (order_id, owner, app_id, environment, sku, subject, amount,
               token_hash(token), key, int(time.time()), policy_id, int(analysis_purchase), int(membership_purchase), checkout_channel))
            return dict(db.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()), token

    def get(self, order_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()
            return dict(row) if row else None

    def open_for_owner(self, owner: str, sku: str, app_id: str, environment: str,
                       policy_id: str | None = None) -> dict | None:
        with self.connect() as db:
            row = db.execute("""SELECT * FROM payment_orders WHERE owner=? AND sku=?
              AND app_id=? AND environment=? AND policy_id IS ? AND status IN ('PENDING_PAYMENT','UNKNOWN')
              ORDER BY created_at DESC LIMIT 1""", (owner, sku, app_id, environment, policy_id)).fetchone()
            return dict(row) if row else None

    def for_token(self, token: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM payment_orders WHERE checkout_hash=?", (token_hash(token),)).fetchone()
            return dict(row) if row else None

    def apply(self, order_id: str, trade_no: str, status: str, event_key: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()
            if not order or (order["trade_no"] and order["trade_no"] != trade_no):
                raise PaymentError("支付交易归属不一致")
            now = int(self.clock())
            inserted = db.execute("INSERT OR IGNORE INTO payment_events VALUES (?,?,?,?,?)",
                                  (event_key, order_id, trade_no, status, now)).rowcount
            if not inserted:
                return
            # Paid receipts are immutable. Late WAIT/CLOSED cannot undo payment.
            if status == "PAID":
                db.execute("INSERT OR IGNORE INTO payment_receipts VALUES (?,?,?)", (order_id, trade_no, now))
                db.execute("UPDATE payment_orders SET status='PAID',trade_no=? WHERE id=?", (trade_no, order_id))
                if order["membership_purchase"] and not order["policy_id"]:
                    db.execute("""INSERT OR IGNORE INTO membership_terms
                      (order_id,owner,app_id,environment,starts_at,expires_at,analysis_total)
                      VALUES (?,?,?,?,?,?,3)""", (order_id,order["owner"],order["app_id"],order["environment"],now,now+MEMBERSHIP_SECONDS))
                if order["policy_id"] and order["analysis_purchase"]:
                    db.execute("""INSERT OR IGNORE INTO policy_analysis_entitlements
                      (order_id,owner,policy_id,app_id,environment,granted_at) VALUES (?,?,?,?,?,?)""",
                      (order_id,order["owner"],order["policy_id"],order["app_id"],order["environment"],now))
            elif order["status"] != "PAID" and status in {"CLOSED", "PENDING_PAYMENT", "UNKNOWN"}:
                db.execute("UPDATE payment_orders SET status=?,trade_no=COALESCE(trade_no,?) WHERE id=?",
                           (status, trade_no or None, order_id))

    def pending(self) -> list[dict]:
        now = int(time.time())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT * FROM payment_orders WHERE status IN ('PENDING_PAYMENT','UNKNOWN')
              AND next_query_at<=? ORDER BY created_at LIMIT 20""", (now,)).fetchall()
            for row in rows:
                delay = min(3600, 15 * 2 ** min(row["attempts"], 8))
                db.execute("UPDATE payment_orders SET next_query_at=?,attempts=attempts+1 WHERE id=?",
                           (now + delay, row["id"]))
            return [dict(row) for row in rows]

    def reserve_refund(self, order_id: str, refund_id: str, amount: str, reason: str) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM payment_refunds WHERE id=?", (refund_id,)).fetchone()
            if existing:
                if (existing["order_id"], existing["amount"], existing["reason"]) != (order_id, amount, reason):
                    raise PaymentError("退款重试必须复用原编号和原参数")
                return dict(existing)
            order = db.execute("SELECT * FROM payment_orders WHERE id=?", (order_id,)).fetchone()
            if not order or order["status"] != "PAID":
                raise PaymentError("仅已确认付款的订单可以申请退款")
            refunds = db.execute("SELECT amount FROM payment_refunds WHERE order_id=? AND status!='FAILED'",
                                 (order_id,)).fetchall()
            if sum((Decimal(r[0]) for r in refunds), Decimal("0")) + Decimal(amount) > Decimal(order["amount"]):
                raise PaymentError("累计退款不能超过订单实付金额")
            db.execute("INSERT INTO payment_refunds(id,order_id,amount,reason,created_at) VALUES (?,?,?,?,?)",
                       (refund_id, order_id, amount, reason, int(time.time())))
            return dict(db.execute("SELECT * FROM payment_refunds WHERE id=?", (refund_id,)).fetchone())

    def get_refund(self, refund_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM payment_refunds WHERE id=?", (refund_id,)).fetchone()
            return dict(row) if row else None

    def finish_refund(self, refund_id: str) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE payment_refunds SET status='SUCCESS' WHERE id=?", (refund_id,))
            record = db.execute("SELECT order_id FROM payment_refunds WHERE id=?", (refund_id,)).fetchone()
            if record:
                order = db.execute("SELECT amount FROM payment_orders WHERE id=?", (record["order_id"],)).fetchone()
                refunded = sum((Decimal(r[0]) for r in db.execute(
                    "SELECT amount FROM payment_refunds WHERE order_id=? AND status='SUCCESS'", (record["order_id"],))), Decimal("0"))
                if order and refunded >= Decimal(order["amount"]):
                    # Stop unused membership benefits; already-started policy grants persist.
                    db.execute("UPDATE membership_terms SET revoked_at=COALESCE(revoked_at,?) WHERE order_id=?",
                               (int(self.clock()),record["order_id"]))
                    db.execute("""UPDATE policy_analysis_entitlements SET revoked_at=?
                      WHERE order_id=? AND started_at IS NULL""", (int(time.time()),record["order_id"]))

    def authorized_analysis_order(self, owner: str, policy_id: str, app_id: str, environment: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("""SELECT o.* FROM payment_orders o
              JOIN policy_analysis_entitlements e ON e.order_id=o.id
              WHERE e.owner=? AND e.policy_id=? AND e.app_id=? AND e.environment=?
                AND e.revoked_at IS NULL AND o.status='PAID' AND o.analysis_purchase=1
                AND o.owner=e.owner AND o.policy_id=e.policy_id
                AND o.app_id=e.app_id AND o.environment=e.environment
              ORDER BY o.created_at DESC, o.rowid DESC LIMIT 1""", (owner,policy_id,app_id,environment)).fetchone()
            return dict(row) if row else None

    def analysis_order(self, owner: str, policy_id: str, app_id: str, environment: str,
                       sku: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("""SELECT * FROM payment_orders WHERE owner=? AND policy_id=?
              AND app_id=? AND environment=? AND sku=? AND analysis_purchase=1
              ORDER BY created_at DESC, rowid DESC LIMIT 1""",
              (owner,policy_id,app_id,environment,sku)).fetchone()
            return dict(row) if row else None

    def analysis_authorized(self, owner: str, policy_id: str, app_id: str,
                            environment: str, *, start: bool = False) -> bool:
        with self.connect() as db:
            if start:
                db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""SELECT e.order_id FROM policy_analysis_entitlements e
              JOIN payment_orders o ON o.id=e.order_id JOIN payment_receipts r ON r.order_id=o.id
              WHERE e.owner=? AND e.policy_id=? AND e.app_id=? AND e.environment=?
                AND e.revoked_at IS NULL AND o.status='PAID' AND o.analysis_purchase=1
                AND o.owner=e.owner AND o.policy_id=e.policy_id
                AND o.app_id=e.app_id AND o.environment=e.environment""",
              (owner,policy_id,app_id,environment)).fetchall()
            if start and rows:
                db.executemany("UPDATE policy_analysis_entitlements SET started_at=COALESCE(started_at,?) WHERE order_id=?",
                               [(int(time.time()),row[0]) for row in rows])
            return bool(rows)

    def pending_refunds(self) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM payment_refunds WHERE status='PROCESSING' AND created_at<=? LIMIT 20",
                                               (int(time.time()) - 10,)).fetchall()]
