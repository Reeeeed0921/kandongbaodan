import logging
import re

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from pydantic import BaseModel
import pytest

from app.security import security_responses, validation_error


@pytest.fixture
def api():
    app = FastAPI()
    app.middleware('http')(security_responses)
    app.add_middleware(CORSMiddleware, allow_origins=['https://app.example'])
    app.add_exception_handler(RequestValidationError, validation_error)

    @app.get('/broken')
    def broken():
        raise RuntimeError('SECRET_PASSWORD /private/data/auth.sqlite3')

    @app.get('/handled')
    def handled():
        raise HTTPException(503, 'SECRET_KEY upstream internal response')

    @app.get('/limited')
    def limited():
        raise HTTPException(429, '请稍后重试', headers={'Retry-After': '60'})

    class Credentials(BaseModel):
        password: int

    @app.post('/api/v1/auth/password/login')
    def login(body: Credentials):
        return {'ok': True}

    @app.post('/api/v1/payments/orders/{order_id}/refund')
    def refund(order_id: str):
        return {'status': 'pending'}

    return app


@pytest.mark.parametrize('path,status', [('/broken', 500), ('/handled', 503)])
def test_server_errors_are_redacted_and_traceable(api, caplog, path, status):
    with TestClient(api) as client, caplog.at_level(logging.WARNING):
        response = client.get(path + '?token=SECRET_QUERY', headers={'X-Request-ID': 'SECRET_ID'})
    assert response.status_code == status
    assert re.fullmatch('[a-f0-9]{32}', response.headers['X-Request-ID'])
    assert response.json()['request_id'] == response.headers['X-Request-ID']
    assert 'SECRET' not in response.text + caplog.text
    assert '/private/data' not in response.text + caplog.text
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.headers['X-Frame-Options'] == 'DENY'
    assert response.headers['X-Request-ID'] in caplog.text


def test_validation_does_not_echo_password(api, caplog):
    with TestClient(api) as client, caplog.at_level(logging.WARNING):
        response = client.post('/api/v1/auth/password/login', json={'password': 'SECRET_PASSWORD'})
    assert response.status_code == 422
    assert response.json()['detail'][0]['loc'] == ['body', 'password']
    assert 'SECRET_PASSWORD' not in response.text + caplog.text
    assert 'input' not in response.json()['detail'][0]
    assert 'login' in caplog.text and 'rejected' in caplog.text
    assert response.headers['Cache-Control'] == 'no-store'


def test_sensitive_audit_has_no_order_token_or_body(api, caplog):
    with TestClient(api) as client, caplog.at_level(logging.WARNING):
        response = client.post('/api/v1/payments/orders/SECRET_ORDER/refund?token=SECRET_QUERY',
                               headers={'Authorization': 'Bearer SECRET_TOKEN'},
                               json={'reason': 'SECRET_REASON'})
    assert response.status_code == 200
    assert 'refund' in caplog.text and 'success' in caplog.text
    assert 'SECRET' not in caplog.text


@pytest.mark.parametrize('path,status', [('/not-found', 404), ('/limited', 429)])
def test_headers_cover_errors_and_preserve_rate_limit(api, path, status):
    with TestClient(api, base_url='https://testserver') as client:
        response = client.get(path)
    assert response.status_code == status
    assert response.headers['Strict-Transport-Security'] == 'max-age=86400'
    assert "frame-ancestors 'none'" in response.headers['Content-Security-Policy']
    assert response.headers['X-Content-Type-Options'] == 'nosniff'
    if status == 429:
        assert response.headers['Retry-After'] == '60'


def test_http_development_does_not_set_hsts(api):
    with TestClient(api) as client:
        assert 'Strict-Transport-Security' not in client.get('/not-found').headers


def test_production_app_installs_security_layer():
    from app.main import app
    with TestClient(app) as client:
        response = client.get('/api/v1/auth/me')
    assert response.status_code == 401
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.headers['X-Frame-Options'] == 'DENY'
    assert 'X-Request-ID' in response.headers


def test_sanitized_failure_preserves_allowed_cors_origin(api):
    with TestClient(api) as client:
        response = client.get('/broken', headers={'Origin': 'https://app.example'})
    assert response.status_code == 500
    assert response.headers['Access-Control-Allow-Origin'] == 'https://app.example'
    assert 'SECRET' not in response.text
