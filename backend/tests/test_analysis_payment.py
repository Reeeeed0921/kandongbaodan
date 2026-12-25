"""Uploaded originals stay free; paid analysis has a server-side policy boundary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import time

import pymupdf
import pytest
from fastapi import FastAPI, BackgroundTasks
from fastapi.testclient import TestClient

from app.api import payments, policies
from app.api.auth import get_auth_store
from app.config import settings
from app.payments.gateway import PaymentConfig, PaymentError, SANDBOX_GATEWAY
from app.payments.service import PaymentService
from app.payments.store import PaymentStore
from app.services.auth_store import AuthStore
from app.services.policy_storage import PolicyStorage
from app.services.policy_ingestion import write_status, read_status


class FakeGateway:
    def __init__(self):
        self.config = PaymentConfig('sandbox', 'isolated-app', 'unused', 'unused', 'isolated-seller',
                                    SANDBOX_GATEWAY, 'http://testserver/api/v1/payments/alipay/return')
        self.calls = []
        self.valid = True

    def call(self, method, data):
        self.calls.append((method, data))
        return {'code': '40004'}

    def page_pay(self, order):
        return '<form action="https://example.invalid" method="post"></form>'

    def verify_params(self, params):
        return self.valid


def paid_event(order, **changes):
    return {'app_id': 'isolated-app', 'seller_id': 'isolated-seller',
            'out_trade_no': order['id'], 'trade_no': 'trade-' + order['id'],
            'total_amount': order['amount'], 'trade_status': 'TRADE_SUCCESS',
            'notify_type': 'trade_status_sync', 'notify_id': 'notify-' + order['id'], **changes}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'analysis_payment_required', True)
    monkeypatch.setattr(settings, 'auto_ingest_on_upload', True)
    for key in ('data_dir', 'uploads_dir', 'parsed_dir', 'summaries_dir', 'vector_store_dir'):
        monkeypatch.setattr(settings, key, tmp_path / key)
    monkeypatch.setenv('ALIPAY_PRODUCTS_JSON', '{}')
    monkeypatch.setenv('ALIPAY_ANALYSIS_SKU', 'policy_analysis')
    store = AuthStore(tmp_path / 'auth.sqlite3')
    storage = PolicyStorage(settings.uploads_dir)
    service = PaymentService(FakeGateway(), PaymentStore(tmp_path / 'payments.sqlite3'))
    monkeypatch.setattr(payments, '_service', lambda: service)
    headers, users = [], []
    with store._connect() as db:
        for phone in ('13800138001', '13800138002'):
            user = store._get_or_create_user(db, phone, int(time.time()))
            token = store._create_session(db, user.id, int(time.time()))
            users.append(user)
            headers.append({'Authorization': 'Bearer ' + token})
    app = FastAPI()
    app.include_router(policies.router, prefix='/api/v1')
    app.include_router(payments.router, prefix='/api/v1')
    app.dependency_overrides[get_auth_store] = lambda: store
    app.dependency_overrides[policies.get_storage] = lambda: storage
    with TestClient(app) as client:
        yield client, storage, service, headers, users, app
    policies._active_ingestions.clear()


def upload(api, *, batch=False):
    client, _, _, headers, _, _ = api
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 40), 'Fictional policy for payment boundary tests')
        content = doc.tobytes()
    path = '/api/v1/policies/upload-batch' if batch else '/api/v1/policies/upload'
    files = [('files' if batch else 'file', ('test.pdf', content, 'application/pdf'))]
    response = client.post(path, files=files, headers=headers[0])
    assert response.status_code == 200, response.text
    return response.json()['policy_id']


def checkout(api, policy_id, key='payment_request_0001'):
    client, _, _, headers, _, _ = api
    response = client.post(f'/api/v1/policies/{policy_id}/analysis-payment',
                           json={'idempotency_key': key}, headers=headers[0])
    assert response.status_code == 200, response.text
    return response.json()['order']


def test_mobile_analysis_checkout_selects_mobile_channel_without_granting_access(api, monkeypatch):
    monkeypatch.setenv('ALIPAY_MOBILE_WEB_ENABLED', 'true')
    client, _, service, headers, _, _ = api
    policy_id = upload(api)
    response = client.post(f'/api/v1/policies/{policy_id}/analysis-payment',
        json={'idempotency_key': 'mobile_analysis_request'},
        headers={**headers[0], 'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile'})
    assert response.status_code == 200
    order = service.store.get(response.json()['order']['id'])
    assert order['checkout_channel'] == 'mobile' and order['status'] == 'PENDING_PAYMENT'
    assert not service.store.analysis_authorized(order['owner'], policy_id, order['app_id'], order['environment'])


@pytest.mark.parametrize('batch', [False, True])
def test_upload_never_starts_analysis_even_when_old_auto_ingest_is_true(api, monkeypatch, batch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Uploading must not schedule analysis')
    monkeypatch.setattr(policies, '_schedule_ingestion', forbidden)
    policy_id = upload(api, batch=batch)
    client, storage, service, headers, _, _ = api
    metadata = json.loads((storage.policy_dir(policy_id) / 'metadata.json').read_text())
    assert metadata['analysis_payment_required'] is True
    status = client.get(f'/api/v1/policies/{policy_id}/status', headers=headers[0]).json()
    assert status['status'] == 'uploaded' and status['payment_required'] is True
    assert client.get('/api/v1/policies', headers=headers[0]).json()['policies'][0]['payment_required'] is True
    assert client.get(f'/api/v1/policies/{policy_id}/document', headers=headers[0]).status_code == 200
    assert not service.gateway.calls


@pytest.mark.parametrize('suffix,method,payload', [
    ('analyze', 'post', None), ('retry', 'post', None), ('parse', 'post', None),
    ('chunk', 'post', None), ('index', 'post', None),
    ('search', 'post', {'query': 'coverage'}), ('ask', 'post', {'query': 'coverage'}),
    ('verify-claim', 'post', {'claim': 'coverage'}), ('summary', 'get', None),
])
def test_unpaid_legacy_endpoints_are_402_before_costly_dependency(api, suffix, method, payload):
    policy_id = upload(api)
    client, _, _, headers, _, app = api
    def forbidden():
        raise AssertionError('Paid dependency initialized before payment gate')
    for dependency in (policies.get_parser_service, policies.get_chunker_service, policies.get_indexer,
                       policies.get_retriever, policies.get_reranker_pipeline, policies.get_rag_pipeline,
                       policies.get_claim_pipeline, policies.get_summary_pipeline):
        app.dependency_overrides[dependency] = forbidden
    response = getattr(client, method)(f'/api/v1/policies/{policy_id}/{suffix}',
                                      headers=headers[0], **({'json': payload} if payload else {}))
    assert response.status_code == 402, response.text


def test_payment_status_is_local_and_configuration_failure_is_closed(api, monkeypatch):
    policy_id = upload(api)
    client, _, service, headers, _, _ = api
    status = client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()
    assert status == {'policy_id': policy_id, 'payment_required': True, 'paid': False, 'available': True,
                      'environment': 'sandbox', 'sku': 'policy_analysis',
                      'subject': '保单分析（沙箱测试）', 'amount': '0.01', 'order': None, 'message': None,
                      'membership_remaining': 0}
    assert not service.gateway.calls
    def unavailable():
        raise PaymentError('not configured')
    monkeypatch.setattr(payments, '_service', unavailable)
    status = client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()
    assert not status['available'] and status['payment_required'] and not status['paid']
    assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 402


def test_order_owner_policy_scope_and_amount_cannot_be_changed_by_client(api):
    first, second = upload(api), upload(api)
    client, _, service, headers, users, _ = api
    first_order = checkout(api, first)
    assert first_order['policy_id'] == first and first_order['amount'] == '0.01'
    assert checkout(api, first, 'payment_request_0002')['id'] == first_order['id']
    assert checkout(api, second, 'payment_request_0003')['id'] != first_order['id']
    assert client.post(f'/api/v1/policies/{second}/analysis-payment',
        json={'idempotency_key': 'payment_request_0001'}, headers=headers[0]).status_code == 503
    for suffix in ('analysis-payment', 'status'):
        assert client.get(f'/api/v1/policies/{first}/{suffix}', headers=headers[1]).status_code == 404
    assert client.post('/api/v1/payments/orders', headers=headers[1], json={
        'sku': 'policy_analysis', 'policy_id': first, 'idempotency_key': 'foreign_request_001'}).status_code == 404
    assert client.post(f'/api/v1/policies/{first}/analysis-payment', headers=headers[0], json={
        'idempotency_key': 'tampered_request_001', 'amount': '0.00'}).status_code == 422
    assert service.notify(paid_event(first_order))
    assert not service.store.analysis_authorized(users[1].id, first, 'isolated-app', 'sandbox')
    assert not service.store.analysis_authorized(users[0].id, second, 'isolated-app', 'sandbox')
    assert not service.store.analysis_authorized(users[0].id, first, 'isolated-app', 'production')
    assert not service.store.analysis_authorized(users[0].id, first, 'other-app', 'sandbox')


def test_verified_payment_authorizes_once_and_failed_analysis_retries_free(api, monkeypatch):
    policy_id = upload(api)
    client, _, service, headers, users, _ = api
    order = checkout(api, policy_id)
    event = paid_event(order)
    service.gateway.valid = False
    assert not service.notify(event)
    service.gateway.valid = True
    with pytest.raises(PaymentError):
        service.notify({**event, 'total_amount': '1.00'})
    assert service.notify(event) and service.notify(event)
    with service.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM policy_analysis_entitlements').fetchone()[0] == 1
    calls = []
    def fake_ingest(pid):
        calls.append(pid)
        write_status(pid, 'failed', 'index', 'isolated failure')
    monkeypatch.setattr(policies, '_run_ingestion', fake_ingest)
    assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 200
    assert read_status(policy_id)['status'] == 'failed'
    assert client.post(f'/api/v1/policies/{policy_id}/retry', headers=headers[0]).status_code == 200
    assert calls == [policy_id, policy_id]
    assert service.store.analysis_authorized(users[0].id, policy_id, 'isolated-app', 'sandbox')
    assert client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()['paid'] is True


def test_concurrent_start_registers_one_job_and_ready_is_idempotent(api, monkeypatch):
    policy_id = upload(api)
    _, storage, service, _, users, app = api
    order = checkout(api, policy_id)
    service.notify(paid_event(order))
    # Hold the BackgroundTasks unexecuted so concurrent requests see the live registration.
    def start():
        policies.require_analysis_payment(policy_id, users[0], storage)
        task = BackgroundTasks()
        result = policies.analyze_policy(policy_id, task, storage, users[0], app.dependency_overrides[get_auth_store]())
        return result, len(task.tasks)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: start(), range(8)))
    assert sum(count for _, count in outcomes) == 1
    assert all(body['status'] == 'processing' for body, _ in outcomes)
    policies._active_ingestions.discard(policy_id)
    write_status(policy_id, 'ready', 'ready')
    assert start()[1] == 0


def test_refund_revokes_unused_authorization_and_demo_never_unlocks(api):
    policy_id = upload(api)
    _, _, service, _, users, _ = api
    demo, _ = service.create(users[0].id, 'sandbox_experience', 'demo_request_0001', demo=True)
    service.notify(paid_event(demo))
    assert not service.store.analysis_authorized(users[0].id, policy_id, 'isolated-app', 'sandbox')
    order = checkout(api, policy_id)
    service.notify(paid_event(order))
    service.store.reserve_refund(order['id'], 'refund_request_001', order['amount'], 'unused')
    service.store.finish_refund('refund_request_001')
    assert not service.store.analysis_authorized(users[0].id, policy_id, 'isolated-app', 'sandbox')
    assert service.notify(paid_event(order))  # duplicate payment does not restore revoked access
    assert not service.store.analysis_authorized(users[0].id, policy_id, 'isolated-app', 'sandbox')


def test_production_needs_explicit_price_and_old_ready_policy_keeps_access(api):
    policy_id = upload(api)
    client, storage, service, headers, _, _ = api
    service.gateway.config = replace(service.config, environment='production')
    status = client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()
    assert status['payment_required'] and not status['available'] and status['amount'] is None
    metadata = storage.policy_dir(policy_id) / 'metadata.json'
    metadata.unlink()
    # Unfinished legacy uploads still need payment.
    assert client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()['payment_required']
    write_status(policy_id, 'ready', 'ready')
    status = client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()
    assert not status['payment_required']


def test_validation_does_not_start_analysis_and_refund_blocks_queued_job(api, monkeypatch):
    import asyncio
    policy_id = upload(api)
    client, storage, service, headers, users, app = api
    order = checkout(api, policy_id)
    service.notify(paid_event(order))
    app.dependency_overrides[policies.get_rag_pipeline] = lambda: None
    assert client.post(f"/api/v1/policies/{policy_id}/ask", headers=headers[0], json={}).status_code == 422
    with service.store.connect() as db:
        assert db.execute("SELECT started_at FROM policy_analysis_entitlements").fetchone()[0] is None
    tasks = BackgroundTasks()
    policies.analyze_policy(policy_id, tasks, storage, users[0], app.dependency_overrides[get_auth_store]())
    calls = []
    monkeypatch.setattr(policies, '_run_ingestion', lambda pid: calls.append(pid))
    service.store.reserve_refund(order['id'], 'refund_queued_001', order['amount'], 'before start')
    service.store.finish_refund('refund_queued_001')
    asyncio.run(tasks())
    assert calls == []
    assert read_status(policy_id)['status'] == 'failed'


def test_paid_order_survives_product_sku_change(api, monkeypatch):
    policy_id = upload(api)
    client, _, service, headers, _, _ = api
    order = checkout(api, policy_id)
    service.notify(paid_event(order))
    monkeypatch.setenv('ALIPAY_ANALYSIS_SKU', 'new_analysis_sku')
    response = client.post(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0],
                           json={'idempotency_key': 'new_request_0001'})
    assert response.status_code == 200, response.text
    assert response.json()['order']['id'] == order['id']
    assert response.json()['payment_html'] is None


def test_missing_official_sdk_fails_payment_config_without_breaking_routes(monkeypatch):
    # Exercise import in a clean interpreter; do not read sandbox credentials.
    import subprocess, sys, os
    code = """
import sys, importlib.abc
class BlockAlipay(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'alipay' or fullname.startswith('alipay.'):
            raise ImportError('isolated missing SDK')
sys.meta_path.insert(0, BlockAlipay())
from app.api.policies import router
from app.payments.gateway import SDK_AVAILABLE, load_payment_config, PaymentError
assert not SDK_AVAILABLE
try:
    load_payment_config()
except PaymentError as exc:
    assert 'SDK' in str(exc)
else:
    raise AssertionError('Missing SDK must fail closed')
assert any(r.path == '/policies/upload' for r in router.routes)
print('missing SDK: base routes import; payment unavailable')
"""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', DEEPSEEK_API_KEY='',
               DEEPSEEK_SEARCH_API_KEY='', DEEPSEEK_FETCH_API_KEY='', SILICONFLOW_API_KEY='')
    result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr[-2000:]


def test_notify_racing_checkout_reuses_paid_order_without_new_form(api, monkeypatch):
    policy_id = upload(api)
    client, _, service, headers, _, _ = api
    order = checkout(api, policy_id)
    original_lookup = service.store.open_for_owner
    def confirm_before_pending_lookup(*args, **kwargs):
        service.notify(paid_event(order))
        return original_lookup(*args, **kwargs)
    monkeypatch.setattr(service.store, 'open_for_owner', confirm_before_pending_lookup)
    response = client.post(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0],
                           json={'idempotency_key': 'racing_request_0002'})
    assert response.status_code == 200, response.text
    assert response.json()['order']['id'] == order['id']
    assert response.json()['order']['status'] == 'PAID'
    assert response.json()['payment_html'] is None
    with service.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM payment_orders').fetchone()[0] == 1
