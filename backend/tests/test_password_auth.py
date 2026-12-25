import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_store, get_sms_auth_sender
from app.main import app
from app.services.auth_store import AuthStore
from app.services.aliyun_sms_auth import AliyunSmsAuthentication, configured_sms_auth


class FakeSms:
    def __init__(self):
        self.sent = {}
        self.fail = False
    def send_code(self, phone, code, purpose):
        if self.fail:
            raise RuntimeError('failure')
        self.sent[phone] = code


@pytest.fixture
def api(tmp_path):
    store, sms = AuthStore(tmp_path / 'auth.sqlite3'), FakeSms()
    app.dependency_overrides[get_auth_store] = lambda: store
    app.dependency_overrides[get_sms_auth_sender] = lambda: sms
    with TestClient(app) as client:
        yield client, store, sms
    app.dependency_overrides.clear()


def request_code(client, sms, phone, purpose, token=None):
    response = client.post('/api/v1/auth/password/code', json={'phone': phone, 'purpose': purpose},
                           headers={'Authorization': 'Bearer ' + token} if token else {})
    assert response.status_code == 200
    assert sms.sent[phone] not in response.text
    return sms.sent[phone]


def set_password(client, phone, purpose, code, password, token=None):
    return client.post('/api/v1/auth/password/set',
        json={'phone':phone, 'purpose':purpose, 'code':code, 'password':password},
        headers={'Authorization': 'Bearer ' + token} if token else {})


def test_registration_login_reset_change_and_isolation(api):
    client, store, sms = api
    phone = '13800138001'
    code = request_code(client, sms, phone, 'register')
    assert set_password(client, phone, 'reset', code, 'password123').status_code == 400
    registered = set_password(client, phone, 'register', code, 'password123')
    assert registered.status_code == 200
    original = registered.json()
    assert set_password(client, phone, 'register', code, 'password123').status_code == 400
    assert client.post('/api/v1/auth/password/login', json={'phone':phone, 'password':'incorrect'}).status_code == 401
    login = client.post('/api/v1/auth/password/login', json={'phone':phone, 'password':'password123'})
    assert login.status_code == 200 and login.json()['user']['id'] == original['user']['id']
    store.bind_policy('test-policy', original['user']['id'])
    assert store.owns_policy('test-policy', login.json()['user']['id'])
    assert client.post('/api/v1/auth/password/code',json={'phone':phone,'purpose':'change'}).status_code == 401
    with sqlite3.connect(store.path) as db:
        db.execute('UPDATE otp_requests SET requested_at=requested_at-61')
    reset_code = request_code(client, sms, phone, 'reset')
    reset = set_password(client,phone,'reset',reset_code,'newpassword123')
    assert reset.status_code == 200 and reset.json()['user']['id'] == original['user']['id']
    assert client.get('/api/v1/auth/me',headers={'Authorization':'Bearer '+login.json()['access_token']}).status_code == 401
    assert client.post('/api/v1/auth/password/login',json={'phone':phone,'password':'password123'}).status_code == 401
    token = reset.json()['access_token']
    with sqlite3.connect(store.path) as db:
        db.execute('UPDATE otp_requests SET requested_at=requested_at-61')
    change_code = request_code(client,sms,phone,'change',token)
    changed = set_password(client,phone,'change',change_code,'finalpassword123',token)
    assert changed.status_code == 200
    assert client.get('/api/v1/auth/me',headers={'Authorization':'Bearer '+token}).status_code == 401
    assert client.post('/api/v1/auth/password/login',json={'phone':phone,'password':'finalpassword123'}).status_code == 200
    with sqlite3.connect(store.path) as db:
        salt, digest = db.execute('select salt,digest from password_credentials').fetchone()
    assert b'finalpassword123' not in salt + digest


def test_sms_failure_and_login_limits(api):
    client, store, sms = api
    sms.fail = True
    phone = '13800138002'
    assert client.post('/api/v1/auth/password/code',json={'phone':phone,'purpose':'register'}).status_code == 503
    with sqlite3.connect(store.path) as db:
        assert db.execute('select count(*) from password_codes').fetchone()[0] == 0
    for _ in range(10):
        assert client.post('/api/v1/auth/password/login',json={'phone':phone,'password':'password123'}).status_code == 401
    assert client.post('/api/v1/auth/password/login',json={'phone':phone,'password':'password123'}).status_code == 429


def test_pnvs_request_uses_sms_auth_and_approved_template():
    class Client:
        def send_sms_verify_code(self, request):
            self.request = request
            return SimpleNamespace(body=SimpleNamespace(code='OK'))
    client = Client()
    sender = AliyunSmsAuthentication(client,'签名',{'register':'100001'})
    sender.send_code('13800138001','012345','register')
    assert client.request.phone_number == '13800138001'
    assert client.request.template_code == '100001'
    assert json.loads(client.request.template_param) == {'code':'012345','min':'5'}
    assert client.request.return_verify_code is False


def test_pnvs_requires_complete_explicit_configuration(monkeypatch):
    names = ('ALIYUN_SMS_ACCESS_KEY_ID','ALIYUN_SMS_ACCESS_KEY_SECRET','ALIYUN_PNVS_SIGN_NAME',
             'ALIYUN_PNVS_REGISTER_TEMPLATE','ALIYUN_PNVS_RESET_TEMPLATE','ALIYUN_PNVS_CHANGE_TEMPLATE')
    monkeypatch.setenv('SMS_PROVIDER', 'aliyun_pnvs')
    for name in names:
        monkeypatch.delenv(name, raising=False)
    assert configured_sms_auth() is None
    for name in names:
        monkeypatch.setenv(name, 'example')
    assert isinstance(configured_sms_auth(), AliyunSmsAuthentication)


def test_legacy_sms_login_disabled_by_default(api, monkeypatch):
    client, _, _ = api
    monkeypatch.delenv('AUTH_LEGACY_SMS_TEST_ENABLED', raising=False)
    assert client.post('/api/v1/auth/sms/verify',json={'phone':'13800138001','code':'123456'}).status_code == 404
