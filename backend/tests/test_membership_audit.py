"""Independent membership boundary/concurrency audit; no provider calls or credentials."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.payments.gateway import PaymentConfig, PaymentError, SANDBOX_GATEWAY
from app.payments.membership_store import MembershipRequired, RadarQuotaExceeded
from app.payments.service import PaymentService
from app.payments.store import PaymentStore

OWNER, APP, ENV = "audit-member", "audit-app", "sandbox"
TERM_SECONDS = 30 * 86400


@pytest.fixture
def ledger(tmp_path):
    now = [datetime(2026, 11, 14, 8, tzinfo=timezone.utc).timestamp()]
    store = PaymentStore(tmp_path / "audit-payments.sqlite3", clock=lambda: now[0])
    return store, now


def _membership_order(store, *, owner=OWNER, app=APP, environment=ENV, key="audit_member_0001"):
    return store.create(owner, app, environment, "membership_30d", "会员", "0.02", key,
                        membership_purchase=True)[0]


def _grant(store):
    order = _membership_order(store)
    store.apply(order["id"], "audit-trade", "PAID", "audit-first-paid")
    return order


def _state(store, owner=OWNER, app=APP, environment=ENV):
    return store.membership_state(owner, app, environment)


def test_concurrent_verified_notifications_and_late_queries_grant_once(ledger):
    store, now = ledger
    order = _membership_order(store)
    gateway = SimpleNamespace(
        config=PaymentConfig(ENV, APP, "unused", "unused", "audit-seller", SANDBOX_GATEWAY,
                             "http://testserver/api/v1/payments/alipay/return"),
        verify_params=lambda params: True,
    )
    service = PaymentService(gateway, store)
    event = {"app_id": APP, "seller_id": "audit-seller", "out_trade_no": order["id"],
             "trade_no": "audit-trade", "total_amount": "0.02", "trade_status": "TRADE_SUCCESS",
             "notify_type": "trade_status_sync"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(lambda i: service.notify({**event, "notify_id": f"audit-notify-{i % 4}"}), range(24)))
    now[0] += 3600
    store.apply(order["id"], "audit-trade", "PAID", "audit-later-query")
    store.apply(order["id"], "audit-trade", "CLOSED", "audit-late-closed")
    restarted = PaymentStore(store.path, clock=lambda: now[0])
    state = _state(restarted)
    assert state["active"] is True and state["analysis_remaining"] == 3
    assert datetime.fromisoformat(state["expires_at"]).timestamp() == now[0] - 3600 + TERM_SECONDS
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM membership_terms").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM payment_receipts").fetchone()[0] == 1


@pytest.mark.parametrize("field,value", [("app_id", "foreign-app"), ("seller_id", "foreign-seller"),
                                         ("total_amount", "0.01")])
def test_untrusted_payment_result_cannot_grant_membership(ledger, field, value):
    store, _ = ledger
    order = _membership_order(store)
    gateway = SimpleNamespace(
        config=PaymentConfig(ENV, APP, "unused", "unused", "audit-seller", SANDBOX_GATEWAY,
                             "http://testserver/api/v1/payments/alipay/return"),
        verify_params=lambda params: True,
    )
    event = {"app_id": APP, "seller_id": "audit-seller", "out_trade_no": order["id"],
             "trade_no": "audit-trade", "total_amount": "0.02", "trade_status": "TRADE_SUCCESS",
             "notify_type": "trade_status_sync", "notify_id": "audit-invalid-notify", field: value}
    with pytest.raises(PaymentError):
        PaymentService(gateway, store).notify(event)
    assert _state(store)["active"] is False


def test_same_policy_concurrent_starts_and_retries_spend_only_one_credit(ledger):
    store, _ = ledger
    _grant(store)
    with ThreadPoolExecutor(max_workers=8) as pool:
        allowed = list(pool.map(lambda _: store.analysis_access(OWNER, "policy-a", APP, ENV, consume=True), range(24)))
    assert all(allowed)
    assert _state(store)["analysis_remaining"] == 2
    restarted = PaymentStore(store.path)
    assert restarted.analysis_access(OWNER, "policy-a", APP, ENV, consume=True)
    # A restarted or failed analysis uses the already granted policy, with no new spend.
    assert store.analysis_access(OWNER, "policy-a", APP, ENV, consume=True)
    assert _state(store)["analysis_remaining"] == 2


def test_different_policy_concurrent_starts_cannot_overspend_last_credit(ledger):
    store, _ = ledger
    _grant(store)
    for policy in ["already-started-a", "already-started-b"]:
        assert store.analysis_access(OWNER, policy, APP, ENV, consume=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: store.analysis_access(OWNER, f"new-policy-{i}", APP, ENV, consume=True), range(16)))
    assert sum(results) == 1
    assert _state(store)["analysis_remaining"] == 0


@pytest.mark.parametrize("owner,app,environment", [("foreign-owner", APP, ENV), (OWNER, "foreign-app", ENV),
                                                  (OWNER, APP, "production")])
def test_membership_and_credits_do_not_cross_owner_app_or_environment(ledger, owner, app, environment):
    store, _ = ledger
    _grant(store)
    assert _state(store, owner, app, environment)["active"] is False
    assert store.analysis_access(owner, "foreign-policy", app, environment, consume=True) is False
    with pytest.raises(MembershipRequired):
        store.reserve_radar(owner, "foreign-job", app, environment)
    assert _state(store)["analysis_remaining"] == 3
    assert _state(store)["radar_used_today"] == 0


def test_exact_expiry_blocks_new_work_but_preserves_failed_policy_retry(ledger):
    store, now = ledger
    _grant(store)
    assert store.analysis_access(OWNER, "failed-policy", APP, ENV, consume=True)
    expires = datetime.fromisoformat(_state(store)["expires_at"]).timestamp()
    now[0] = expires - 1
    assert _state(store)["active"] is True
    now[0] = expires
    assert _state(store)["active"] is False
    assert store.analysis_access(OWNER, "new-policy", APP, ENV, consume=True) is False
    assert store.analysis_access(OWNER, "failed-policy", APP, ENV, consume=True) is True
    with pytest.raises(MembershipRequired):
        store.reserve_radar(OWNER, "expired-new-search", APP, ENV)


def test_radar_concurrent_reservations_obey_two_per_day_and_same_job_idempotency(ledger):
    store, _ = ledger
    _grant(store)
    def reserve(index):
        try:
            store.reserve_radar(OWNER, f"job-{index}", APP, ENV)
            return True
        except RadarQuotaExceeded:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reserve, range(16)))
    assert sum(results) == 2
    assert _state(store)["radar_used_today"] == 2
    successful = next(i for i, allowed in enumerate(results) if allowed)
    store.reserve_radar(OWNER, f"job-{successful}", APP, ENV)
    assert _state(store)["radar_used_today"] == 2


def test_failed_radar_refund_is_idempotent_and_success_cannot_be_refunded(ledger):
    store, _ = ledger
    _grant(store)
    store.reserve_radar(OWNER, "failed-job", APP, ENV)
    store.release_radar("failed-job")
    store.release_radar("failed-job")
    assert _state(store)["radar_remaining_today"] == 2
    store.reserve_radar(OWNER, "successful-job", APP, ENV)
    store.finish_radar("successful-job")
    store.release_radar("successful-job")
    assert _state(store)["radar_used_today"] == 1
    assert _state(store)["radar_remaining_today"] == 1


def test_shanghai_midnight_resets_quota_and_old_failure_does_not_release_today(ledger):
    store, now = ledger
    now[0] = datetime(2026, 11, 14, 15, 59, 59, tzinfo=timezone.utc).timestamp()
    _grant(store)
    store.reserve_radar(OWNER, "yesterday-job", APP, ENV)
    assert _state(store)["radar_used_today"] == 1
    now[0] += 2  # Shanghai crossed midnight while UTC is still the same date.
    assert _state(store)["radar_used_today"] == 0
    store.reserve_radar(OWNER, "today-job-a", APP, ENV)
    store.reserve_radar(OWNER, "today-job-b", APP, ENV)
    store.release_radar("yesterday-job")
    assert _state(store)["radar_used_today"] == 2
    with pytest.raises(RadarQuotaExceeded):
        store.reserve_radar(OWNER, "today-job-c", APP, ENV)


def test_full_refund_revokes_unused_membership_without_rebilling_started_policy(ledger):
    store, _ = ledger
    order = _grant(store)
    assert store.analysis_access(OWNER, 'started-policy', APP, ENV, consume=True)
    store.reserve_refund(order['id'], 'audit_refund_0001', '0.02', 'test refund')
    store.finish_refund('audit_refund_0001')
    assert not _state(store)['active']
    assert _state(store)['analysis_remaining'] == 0
    assert store.analysis_access(OWNER, 'started-policy', APP, ENV, consume=True)
    assert not store.analysis_access(OWNER, 'new-policy', APP, ENV, consume=True)
    store.apply(order['id'], 'audit-trade', 'PAID', 'audit-paid-after-refund')
    assert not _state(store)['active']
    with pytest.raises(MembershipRequired):
        store.reserve_radar(OWNER, 'new-search-after-refund', APP, ENV)
