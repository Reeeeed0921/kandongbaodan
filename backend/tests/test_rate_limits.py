from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.services.rate_limits import Budget, QuotaStore, RateLimited


def test_atomic_quota_and_persistence(tmp_path):
    path = tmp_path / 'quota.db'
    store = QuotaStore(path)
    def reserve(_):
        try:
            store.consume([Budget('shared', 3)], now=100)
            return True
        except RateLimited:
            return False
    with ThreadPoolExecutor(max_workers=10) as pool:
        assert sum(pool.map(reserve, range(16))) == 3
    with pytest.raises(RateLimited):
        QuotaStore(path).consume([Budget('shared', 3)], now=101)
    store.consume([Budget('shared', 3)], now=160)


def test_daily_reset_is_beijing_midnight_and_failed_rules_are_atomic(tmp_path):
    store = QuotaStore(tmp_path / 'quota.db')
    now = datetime(2026, 11, 24, 23, 59, 59, tzinfo=ZoneInfo('Asia/Shanghai')).timestamp()
    store.consume([Budget('global', 1, daily=True)], now)
    with pytest.raises(RateLimited):
        store.consume([Budget('other', 1), Budget('global', 1, daily=True)], now)
    store.consume([Budget('other', 1)], now)
    store.consume([Budget('global', 1, daily=True)], now + 1)


def test_sms_endpoints_share_daily_budget_and_failed_delivery_keeps_budget(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.auth_store import AuthStore
    monkeypatch.setattr(settings, 'sms_daily_limit', 2)
    a = AuthStore(tmp_path / 'auth.db')
    a.reserve_code('13800138001', '123456', 'ip1')
    a.discard_code('13800138001')
    a.reserve_password_code('13800138002', 'register', '123456', 'ip2')
    with pytest.raises(RateLimited):
        AuthStore(a.path).reserve_password_code('13800138003', 'reset', '123456', 'ip3')


def test_sms_ip_budget_does_not_depend_on_phone(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.auth_store import AuthStore
    monkeypatch.setattr(settings, 'sms_ip_ten_minute_limit', 2)
    store = AuthStore(tmp_path / 'auth.db')
    for i in range(2):
        store.reserve_password_code(f'1380013800{i}', 'register', '123456', 'ip1')
    with pytest.raises(RateLimited):
        store.reserve_password_code('13800138003', 'register', '123456', 'ip1')
    store.reserve_password_code('13800138004', 'register', '123456', 'ip2')


def test_upload_file_and_account_budgets_are_shared_across_routes(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.auth_store import AuthStore
    monkeypatch.setattr(settings, 'upload_user_daily_limit', 2)
    monkeypatch.setattr(settings, 'upload_user_daily_files', 3)
    store = AuthStore(tmp_path / 'auth.db')
    store.reserve_upload('u1', 'ip1', 1)
    with pytest.raises(RateLimited):
        store.reserve_upload('u1', 'ip2', 3)
    store.reserve_upload('u1', 'ip2', 2)
    with pytest.raises(RateLimited):
        store.reserve_upload('u1', 'ip3', 1)
    store.reserve_upload('u2', 'ip3', 1)


def test_site_limit_and_spoofed_ip_headers(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.main import app
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'site_ip_minute_limit', 2)
    with TestClient(app) as client:
        assert client.get('/health').status_code == 200
        assert client.get('/health', headers={'X-Forwarded-For': '8.8.8.8'}).status_code == 200
        result = client.get('/health', headers={'X-Forwarded-For': '1.1.1.1'})
        assert result.status_code == 429
        assert int(result.headers['Retry-After']) > 0
        assert result.headers['Cache-Control'] == 'no-store'


def test_upload_routes_enforce_one_shared_budget(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import get_auth_store, get_current_user
    from app.api.policies import get_storage
    from app.config import settings
    from app.main import app
    from app.services.auth_store import AuthStore
    from app.services.policy_storage import PolicyStorage
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'upload_user_daily_limit', 1)
    store = AuthStore(tmp_path / 'auth.db')
    _, user = store.create_mock_session()
    storage = PolicyStorage(base_dir=tmp_path / 'uploads')
    app.dependency_overrides[get_auth_store] = lambda: store
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_storage] = lambda: storage
    pdf = b'%PDF-1.4\n%%EOF\n'
    try:
        with TestClient(app) as client:
            assert client.post('/api/v1/policies/upload', files={'file': ('a.pdf', pdf, 'application/pdf')}).status_code == 200
            result = client.post('/api/v1/policies/upload-batch', files=[('files', ('a.pdf', pdf, 'application/pdf'))])
            assert result.status_code == 429
            assert int(result.headers['Retry-After']) > 0
            assert len(list(storage.base_dir.iterdir())) == 1
    finally:
        app.dependency_overrides.clear()


def test_sms_api_rejects_before_contacting_provider(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import get_auth_store, get_sms_auth_sender
    from app.config import settings
    from app.main import app
    from app.services.auth_store import AuthStore
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'sms_daily_limit', 1)
    store = AuthStore(tmp_path / 'auth.db')
    calls = []
    class Sender:
        def send_code(self, *args):
            calls.append(args)
    app.dependency_overrides[get_auth_store] = lambda: store
    app.dependency_overrides[get_sms_auth_sender] = lambda: Sender()
    try:
        with TestClient(app) as client:
            for phone, status in [('13800138001', 200), ('13800138002', 429)]:
                result = client.post('/api/v1/auth/password/code', json={'phone': phone, 'purpose': 'register'})
                assert result.status_code == status
            assert int(result.headers['Retry-After']) > 0
            assert len(calls) == 1
    finally:
        app.dependency_overrides.clear()


def test_anonymous_upload_limits_apply_before_body_parsing(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.main import app
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    monkeypatch.setattr(settings, 'upload_ip_minute_limit', 1)
    with TestClient(app) as client:
        first = client.post('/api/v1/policies/upload')
        assert first.status_code in {401, 422}
        second = client.post('/api/v1/policies/upload-batch')
        assert second.status_code == 429
        assert int(second.headers['Retry-After']) > 0
