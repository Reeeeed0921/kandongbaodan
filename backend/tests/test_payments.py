"""Payment trust boundaries and durable retries; never contacts Alipay."""
import base64
import json
import time
from dataclasses import replace

import pytest
import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import payments
from app.api.auth import get_current_user
from app.payments.gateway import AlipayGateway, PaymentConfig, PaymentError, SANDBOX_GATEWAY
from app.payments.service import PaymentService, money
from app.payments.store import PaymentStore
from app.services.auth_store import AuthUser
from alipay.aop.api.util.SignatureUtils import get_sign_content


class FakeGateway:
    def __init__(self):
        self.config = PaymentConfig("sandbox", "test-app", "unused", "unused", "test-seller",
                                    SANDBOX_GATEWAY, "http://testserver/api/v1/payments/alipay/return")
        self.responses = {}
        self.calls = []
        self.valid = True

    def call(self, name, data):
        self.calls.append((name, data))
        result = self.responses.get(name, {"code": "40004"})
        if isinstance(result, Exception):
            raise result
        return result

    def verify_params(self, params):
        return self.valid

    def page_pay(self, order):
        return '<form method="post" action="https://example.invalid"><input type="submit"></form>'


@pytest.fixture
def service(tmp_path):
    return PaymentService(FakeGateway(), PaymentStore(tmp_path / "payment.sqlite3"))


def order(service, owner="user-a", key="request_0001"):
    return service.create(owner, "sandbox_experience", key, demo=True)[0]


def result(order, **changes):
    return {"code": "10000", "app_id": "test-app", "seller_id": "test-seller",
            "out_trade_no": order["id"], "trade_no": "test-trade",
            "total_amount": order["amount"], "trade_status": "TRADE_SUCCESS",
            "notify_type": "trade_status_sync", "notify_id": "test-notify", **changes}


def test_decimal_and_order_idempotency(service):
    assert money("0.1") == "0.10"
    for amount in ["NaN", "0", "0.001", "1e2", "-1", "100000000.01"]:
        with pytest.raises(PaymentError):
            money(amount)
    first, token = service.create("user-a", "sandbox_experience", "request_0001", demo=True)
    second, next_token = service.create("user-a", "sandbox_experience", "request_0001", demo=True)
    assert first["id"] == second["id"] and token and next_token is None
    assert service.store.for_token(token)["id"] == first["id"]


def test_notification_business_checks_and_persistent_deduplication(service):
    payment = order(service)
    event = result(payment)
    for changes in [{"seller_id": "other"}, {"app_id": "other"}, {"total_amount": "1.00"},
                    {"out_trade_no": "unknown"}, {"trade_no": ""}]:
        try:
            assert not service.notify({**event, **changes})
        except PaymentError:
            pass
        assert service.store.get(payment["id"])["status"] == "PENDING_PAYMENT"
    service.gateway.valid = False
    assert not service.notify(event)
    service.gateway.valid = True
    assert service.notify(event) and service.notify(event)
    restarted = PaymentStore(service.store.path)
    assert restarted.get(payment["id"])["status"] == "PAID"
    with restarted.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM payment_receipts").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM payment_events").fetchone()[0] == 1
    assert service.notify(result(payment, trade_status="WAIT_BUYER_PAY", notify_id="late"))
    assert restarted.get(payment["id"])["status"] == "PAID"


@pytest.mark.parametrize("field", ["out_biz_no", "gmt_refund", "refund_fee"])
def test_refund_notification_never_marks_paid(service, field):
    payment = order(service)
    assert service.notify(result(payment, **{field: "refund-event"}))
    assert service.store.get(payment["id"])["status"] == "PENDING_PAYMENT"


def test_query_states_validation_and_background_recovery(service):
    payment = order(service)
    for raw, expected in [("WAIT_BUYER_PAY", "PENDING_PAYMENT"), ("mystery", "UNKNOWN"), ("TRADE_CLOSED", "CLOSED")]:
        service.gateway.responses["query"] = result(payment, trade_status=raw)
        assert service.query(payment)["status"] == expected
    service.gateway.responses["query"] = result(payment, total_amount="10.00")
    with pytest.raises(PaymentError):
        service.query(payment)
    service.gateway.responses["query"] = PaymentError("network")
    pending = order(service, owner="another-user", key="request_0002")
    service.reconcile()
    assert service.store.get(pending["id"])["attempts"] == 1
    assert service.store.get(pending["id"])["status"] == "PENDING_PAYMENT"
    with service.store.connect() as db:
        db.execute("UPDATE payment_orders SET next_query_at=0 WHERE id=?", (pending["id"],))
    service.gateway.responses["query"] = result(pending)
    service.reconcile()
    assert service.store.get(pending["id"])["status"] == "PAID"


def test_refund_uncertainty_reserves_amount_and_reuses_request(service):
    payment = order(service)
    service.notify(result(payment))
    payment = service.store.get(payment["id"])
    service.gateway.responses["refund"] = PaymentError("timeout")
    with pytest.raises(PaymentError):
        service.refund(payment, "refund_0001", "0.01", "reason")
    with pytest.raises(PaymentError, match="累计"):
        service.refund(payment, "refund_0002", "0.01", "reason")
    with pytest.raises(PaymentError, match="原参数"):
        service.refund(payment, "refund_0001", "0.01", "changed")
    service.gateway.responses["refund"] = result(payment, fund_change="N")
    assert service.refund(payment, "refund_0001", "0.01", "reason")["status"] == "PROCESSING"
    with service.store.connect() as db:
        db.execute("UPDATE payment_refunds SET created_at=?", (int(time.time()) - 11,))
    service.gateway.responses["refund_query"] = result(payment, out_request_no="refund_0001",
        refund_amount="0.01", refund_status="REFUND_PROCESSING")
    assert service.refund_query(service.store.get_refund("refund_0001"))["status"] == "PROCESSING"
    service.gateway.responses["refund_query"]["refund_status"] = "REFUND_SUCCESS"
    assert service.refund_query(service.store.get_refund("refund_0001"))["status"] == "SUCCESS"


def test_paid_close_is_rejected(service):
    payment = order(service)
    service.gateway.responses["query"] = result(payment)
    with pytest.raises(PaymentError, match="已付款"):
        service.close(payment)
    assert not any(name == "close" for name, _ in service.gateway.calls)


def test_official_sdk_verifies_and_rejects_tampered_notifications():
    # Test-only keys, unrelated to the project's sandbox or production config.
    public, private = rsa.newkeys(1024)
    public_text = "".join(public.save_pkcs1("PEM").decode().splitlines()[1:-1])
    # SDK expects a SubjectPublicKeyInfo public key; generate it using the
    # installed package's standard key exporter for this isolated fixture.
    from Crypto.PublicKey import RSA
    public_text = "".join(RSA.import_key(public.save_pkcs1()).export_key().decode().splitlines()[1:-1])
    config = PaymentConfig("sandbox", "test-app", "unused", public_text, "seller",
                           SANDBOX_GATEWAY, "http://testserver/api/v1/payments/alipay/return")
    gateway = AlipayGateway(config)
    params = {"app_id": "test-app", "total_amount": "0.01", "out_trade_no": "test-order"}
    params["sign"] = base64.b64encode(rsa.sign(get_sign_content(params).encode(), private, "SHA-256")).decode()
    params["sign_type"] = "RSA2"
    assert gateway.verify_params(params)
    assert not gateway.verify_params({**params, "total_amount": "1.00"})
    assert not gateway.verify_params({**params, "sign_type": "RSA"})


@pytest.fixture
def client(service):
    app = FastAPI()
    app.include_router(payments.router, prefix="/api/v1")
    app.dependency_overrides[payments.get_payment_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: AuthUser("user-a", "test")
    with TestClient(app) as client:
        yield client


def test_http_ownership_return_shell_and_admin_boundary(client, service):
    foreign = order(service, owner="user-b")
    assert client.get(f"/api/v1/payments/orders/{foreign['id']}").status_code == 404
    shell = client.get("/api/v1/payments/alipay/return")
    assert shell.status_code == 200 and "尚无可确认" in shell.text
    assert client.post(f"/api/v1/payments/orders/{foreign['id']}/refund",
        json={"out_request_no": "refund_0001", "amount": "0.01"}).status_code == 401
    assert client.get("/api/v1/payments/alipay/browser-status").status_code == 404


def test_browser_demo_csrf_and_production_boundary(client, service):
    assert client.get("/api/v1/payments/alipay/experience").status_code == 200
    body = {"sku": "sandbox_experience", "idempotency_key": "request_0001"}
    assert client.post("/api/v1/payments/alipay/experience", json=body).status_code == 403
    response = client.post("/api/v1/payments/alipay/experience", json=body,
                           headers={"Origin": "http://testserver"})
    assert response.status_code == 200 and "<form" in response.json()["payment_html"]
    assert client.get("/api/v1/payments/alipay/browser-status").json()["status"] == "PENDING_PAYMENT"
    service.gateway.config = replace(service.config, environment="production")
    assert client.get("/api/v1/payments/alipay/experience").status_code == 404


def test_notify_fail_is_plaintext_and_rejects_duplicate_fields(client, monkeypatch, service):
    monkeypatch.setattr(payments, "_service", lambda: service)
    response = client.post("/api/v1/payments/alipay/notify", data="app_id=a&app_id=b",
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert response.text == "fail" and response.headers["content-type"].startswith("text/plain")
    assert client.post("/api/v1/payments/alipay/notify", json={}).text == "fail"


def test_sdk_page_form_exact_request_and_signed_response_mode(service, monkeypatch):
    captured = {}
    gateway = AlipayGateway(service.config)
    def capture(request, http_method):
        captured.update(request.get_params())
        assert http_method == "POST"
        return "<form></form>"
    monkeypatch.setattr(gateway.client, "page_execute", capture)
    payment = order(service)
    assert gateway.page_pay(payment) == "<form></form>"
    assert captured["return_url"] == service.config.return_url
    assert "notify_url" not in captured
    assert json.loads(captured["biz_content"])["product_code"] == "FAST_INSTANT_TRADE_PAY"
    assert gateway.sdk_config.skip_sign is False


def test_checkout_failure_does_not_log_exception_details(service, monkeypatch, caplog):
    gateway = AlipayGateway(service.config)
    def fail(*args, **kwargs):
        raise ValueError('sensitive-test-marker')
    monkeypatch.setattr(gateway.client, 'page_execute', fail)
    with pytest.raises(PaymentError, match='暂时无法生成支付页面'):
        gateway.page_pay(order(service))
    assert 'payment_form_generation_failed category=invalid_input' in caplog.text
    assert 'sensitive-test-marker' not in caplog.text


def test_checkout_sdk_signing_failure_records_only_category(service, caplog):
    gateway = AlipayGateway(service.config)
    with pytest.raises(PaymentError, match='暂时无法生成支付页面'):
        gateway.page_pay(order(service))
    assert 'payment_form_generation_failed category=sdk_key_parse' in caplog.text
    assert 'unused' not in caplog.text


def test_mobile_checkout_uses_wap_product_without_changing_amount(service, monkeypatch):
    monkeypatch.setenv('ALIPAY_MOBILE_WEB_ENABLED', 'true')
    gateway = AlipayGateway(service.config)
    captured = {}
    def capture(request, http_method):
        captured.update(request.get_params())
        return '<form></form>'
    monkeypatch.setattr(gateway.client, 'page_execute', capture)
    payment = order(service)
    gateway.page_pay({**payment, 'checkout_channel': 'mobile'})
    assert captured['method'] == 'alipay.trade.wap.pay'
    content = json.loads(captured['biz_content'])
    assert content['product_code'] == 'QUICK_WAP_WAY'
    assert content['total_amount'] == payment['amount']
    assert content['out_trade_no'] == payment['id']


def test_mobile_checkout_closed_by_default_and_cannot_reuse_pc_order(service, monkeypatch):
    monkeypatch.delenv('ALIPAY_MOBILE_WEB_ENABLED', raising=False)
    with pytest.raises(PaymentError, match='手机网站支付尚未开通'):
        service.create('user-a', 'sandbox_experience', 'mobile_request_01', demo=True, checkout_channel='mobile')
    desktop = order(service)
    monkeypatch.setenv('ALIPAY_MOBILE_WEB_ENABLED', 'true')
    with pytest.raises(PaymentError, match='另一设备上的待付款订单'):
        service.create('user-a', 'sandbox_experience', 'mobile_request_02', demo=True, checkout_channel='mobile')
    assert service.store.get(desktop['id'])['status'] == 'PENDING_PAYMENT'


def test_unknown_previous_order_does_not_trigger_second_charge(service):
    first = order(service)
    service.gateway.responses["query"] = PaymentError("timeout")
    repeated = order(service, key="request_0002")
    assert repeated["id"] == first["id"]
    service.gateway.responses["query"] = result(first)
    discovered_paid = order(service, key="request_0003")
    assert discovered_paid["id"] == first["id"] and discovered_paid["status"] == "PAID"


def test_parallel_order_requests_share_one_unsettled_order(service):
    from concurrent.futures import ThreadPoolExecutor
    def create(index):
        return service.store.create("same-user", "test-app", "sandbox", "same-sku",
                                    "test", "0.01", f"parallel_{index:04}")[0]["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(create, range(8)))
    assert len(set(ids)) == 1
