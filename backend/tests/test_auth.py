"""Phone authentication and cross-account policy isolation."""

from __future__ import annotations

import sqlite3
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import policies as policies_api
from app.api.auth import get_auth_store, get_sms_sender
from app.api.policies import get_storage
from app.config import settings
from app.main import app
from app.services.auth_store import AuthStore
from app.services.policy_storage import ORIGINAL_FILENAME, PolicyStorage


_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


class FakeSmsSender:
    def __init__(self) -> None:
        self.sent: dict[str, str] = {}

    def send_code(self, phone: str, code: str) -> None:
        self.sent[phone] = code


@pytest.fixture()
def auth_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv('AUTH_LEGACY_SMS_TEST_ENABLED', 'true')
    auth_store = AuthStore(tmp_path / "auth.sqlite3")
    storage = PolicyStorage(base_dir=tmp_path / "uploads")
    sender = FakeSmsSender()
    monkeypatch.setattr(settings, "auto_ingest_on_upload", False)
    monkeypatch.setattr(settings, "parsed_dir", tmp_path / "parsed")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "auth_mock_enabled", False)
    app.dependency_overrides[get_auth_store] = lambda: auth_store
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_sms_sender] = lambda: sender
    with TestClient(app) as client:
        yield client, auth_store, storage, sender
    app.dependency_overrides.clear()


def _sms_login(client: TestClient, sender: FakeSmsSender, phone: str) -> dict:
    requested = client.post("/api/v1/auth/sms/request", json={"phone": phone})
    assert requested.status_code == 200, requested.text
    assert sender.sent[phone] not in requested.text
    verified = client.post(
        "/api/v1/auth/sms/verify", json={"phone": phone, "code": sender.sent[phone]}
    )
    assert verified.status_code == 200, verified.text
    return verified.json()


def _headers(login: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {login['access_token']}"}


def test_sms_login_is_one_use_and_logout_revokes_session(auth_api) -> None:
    client, auth_store, _, sender = auth_api
    assert client.post("/api/v1/auth/mock-login").status_code == 404
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/policies").status_code == 401

    login = _sms_login(client, sender, "13800138001")
    assert login["token_type"] == "bearer"
    assert login["user"]["phone"] == "13800138001"
    assert client.get("/api/v1/auth/me", headers=_headers(login)).json() == login["user"]
    assert client.post(
        "/api/v1/auth/sms/verify",
        json={"phone": "13800138001", "code": sender.sent["13800138001"]},
    ).status_code == 400

    with sqlite3.connect(auth_store.path) as db:
        token_hashes = [row[0] for row in db.execute("SELECT token_hash FROM sessions")]
    assert login["access_token"] not in token_hashes

    assert client.post("/api/v1/auth/logout", headers=_headers(login)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=_headers(login)).status_code == 401


def test_sms_unavailable_rate_limited_and_attempt_limited(auth_api) -> None:
    client, auth_store, _, sender = auth_api
    app.dependency_overrides[get_sms_sender] = lambda: None
    assert client.post(
        "/api/v1/auth/sms/request", json={"phone": "13800138001"}
    ).status_code == 503
    app.dependency_overrides[get_sms_sender] = lambda: sender
    assert client.post(
        "/api/v1/auth/sms/request", json={"phone": "13800138001"}
    ).status_code == 200
    assert client.post(
        "/api/v1/auth/sms/request", json={"phone": "13800138001"}
    ).status_code == 429
    for _ in range(5):
        assert client.post(
            "/api/v1/auth/sms/verify",
            json={"phone": "13800138001", "code": "999999"},
        ).status_code == 400
    assert client.post(
        "/api/v1/auth/sms/verify",
        json={"phone": "13800138001", "code": sender.sent["13800138001"]},
    ).status_code == 400


def test_expired_sms_code_is_rejected(auth_api) -> None:
    client, auth_store, _, sender = auth_api
    assert client.post(
        "/api/v1/auth/sms/request", json={"phone": "13800138003"}
    ).status_code == 200
    with sqlite3.connect(auth_store.path) as db:
        db.execute("UPDATE otp_challenges SET expires_at = 0 WHERE phone = ?", ("13800138003",))
    assert client.post(
        "/api/v1/auth/sms/verify",
        json={"phone": "13800138003", "code": sender.sent["13800138003"]},
    ).status_code == 400


def test_phone_and_code_reject_non_ascii_digits(auth_api) -> None:
    client, _, _, _ = auth_api
    assert client.post(
        "/api/v1/auth/sms/request", json={"phone": "1380013800١"}
    ).status_code == 422
    assert client.post(
        "/api/v1/auth/sms/verify",
        json={"phone": "13800138001", "code": "١٢٣٤٥٦"},
    ).status_code == 422


def test_mock_account_requires_explicit_flag_and_never_runs_in_production(auth_api, monkeypatch) -> None:
    client, _, _, _ = auth_api
    monkeypatch.setattr(settings, "auth_mock_enabled", True)
    response = client.post("/api/v1/auth/mock-login")
    assert response.status_code == 200
    assert response.json()["user"]["phone"] == "00000000000"
    monkeypatch.setattr(settings, "app_env", "production")
    assert client.post("/api/v1/auth/mock-login").status_code == 404
    assert client.get(
        "/api/v1/auth/me", headers=_headers(response.json())
    ).status_code == 401
    monkeypatch.setattr(settings, "app_env", "prod")
    assert client.post("/api/v1/auth/mock-login").status_code == 404
    assert client.get(
        "/api/v1/auth/me", headers=_headers(response.json())
    ).status_code == 401


def test_users_cannot_list_or_access_each_others_policies(auth_api) -> None:
    client, _, storage, sender = auth_api
    first = _sms_login(client, sender, "13800138001")
    second = _sms_login(client, sender, "13800138002")
    assert first["user"]["id"] != second["user"]["id"]

    uploaded = client.post(
        "/api/v1/policies/upload",
        files={"file": ("mine.pdf", _PDF, "application/pdf")},
        headers=_headers(first),
    )
    assert uploaded.status_code == 200, uploaded.text
    policy_id = uploaded.json()["policy_id"]
    assert storage.exists(policy_id)
    document = client.get(
        f"/api/v1/policies/{policy_id}/document", headers=_headers(first)
    )
    assert document.status_code == 200
    assert document.headers["cache-control"] == "private, no-store"
    listing = client.get("/api/v1/policies", headers=_headers(first))
    assert listing.headers["cache-control"] == "private, no-store"
    assert [item["policy_id"] for item in listing.json()["policies"]] == [policy_id]
    assert client.get("/api/v1/policies", headers=_headers(second)).json() == {"policies": []}

    for suffix in ("", "/status", "/document", "/document-text", "/summary"):
        assert client.get(
            f"/api/v1/policies/{policy_id}{suffix}", headers=_headers(second)
        ).status_code == 404
    for suffix, body in (
        ("/parse", None), ("/chunk", None), ("/retry", None), ("/index", None),
        ("/search", {"query": "等待期"}),
        ("/ask", {"query": "等待期"}),
        ("/verify-claim", {"claim": "等待期为90日"}),
    ):
        assert client.post(
            f"/api/v1/policies/{policy_id}{suffix}", json=body, headers=_headers(second)
        ).status_code == 404
    assert client.delete(
        f"/api/v1/policies/{policy_id}", headers=_headers(second)
    ).status_code == 404
    assert storage.exists(policy_id)


def test_unowned_legacy_policy_is_hidden(auth_api) -> None:
    client, _, storage, sender = auth_api
    login = _sms_login(client, sender, "13800138001")
    legacy = storage.policy_dir("legacy_policy")
    legacy.mkdir(parents=True)
    (legacy / ORIGINAL_FILENAME).write_bytes(_PDF)
    assert client.get("/api/v1/policies", headers=_headers(login)).json() == {"policies": []}
    assert client.get(
        "/api/v1/policies/legacy_policy/document", headers=_headers(login)
    ).status_code == 404


def test_failed_derived_cleanup_keeps_policy_owned_and_retryable(auth_api, monkeypatch) -> None:
    client, auth_store, storage, sender = auth_api
    login = _sms_login(client, sender, "13800138001")
    upload = client.post(
        "/api/v1/policies/upload",
        files={"file": ("retry-delete.pdf", _PDF, "application/pdf")},
        headers=_headers(login),
    )
    assert upload.status_code == 200
    policy_id = upload.json()["policy_id"]
    parsed_dir = settings.parsed_dir / policy_id
    parsed_dir.mkdir(parents=True)
    (parsed_dir / "chunks.json").write_text("{}", encoding="utf-8")

    state = {"vector_fails": True, "summary_fails": False}

    class FakeVectorStore:
        def delete_policy(self, _: str) -> None:
            if state["vector_fails"]:
                raise RuntimeError("private vector backend detail")

    class FakeSummaryStore:
        def delete(self, _: str) -> bool:
            if state["summary_fails"]:
                raise RuntimeError("private summary backend detail")
            return False

    monkeypatch.setattr(policies_api, "HybridMilvusStore", FakeVectorStore)
    monkeypatch.setattr(policies_api, "SummaryCacheStore", FakeSummaryStore)

    def still_owned() -> None:
        assert storage.exists(policy_id)
        assert (parsed_dir / "chunks.json").exists()
        assert auth_store.owns_policy(policy_id, login["user"]["id"])
        listing = client.get("/api/v1/policies", headers=_headers(login)).json()
        assert [item["policy_id"] for item in listing["policies"]] == [policy_id]

    failed_vector = client.delete(f"/api/v1/policies/{policy_id}", headers=_headers(login))
    assert failed_vector.status_code == 503
    assert "private vector" not in failed_vector.text
    still_owned()

    state["vector_fails"] = False
    state["summary_fails"] = True
    failed_summary = client.delete(f"/api/v1/policies/{policy_id}", headers=_headers(login))
    assert failed_summary.status_code == 503
    assert "private summary" not in failed_summary.text
    still_owned()

    state["summary_fails"] = False
    completed = client.delete(f"/api/v1/policies/{policy_id}", headers=_headers(login))
    assert completed.status_code == 200, completed.text
    assert completed.json()["upload"] is True
    assert completed.json()["parsed"] is True
    assert not storage.exists(policy_id)
    assert not parsed_dir.exists()
    assert not auth_store.owns_policy(policy_id, login["user"]["id"])
    assert client.get("/api/v1/policies", headers=_headers(login)).json() == {"policies": []}


def test_partial_source_removal_can_retry_by_owner(auth_api, monkeypatch) -> None:
    client, auth_store, storage, sender = auth_api
    login = _sms_login(client, sender, "13800138001")
    upload = client.post(
        "/api/v1/policies/upload",
        files={"file": ("partial.pdf", _PDF, "application/pdf")},
        headers=_headers(login),
    )
    assert upload.status_code == 200
    policy_id = upload.json()["policy_id"]
    upload_dir = storage.policy_dir(policy_id)

    class FakeVectorStore:
        def delete_policy(self, _: str) -> None:
            pass

    class FakeSummaryStore:
        def delete(self, _: str) -> bool:
            return False

    monkeypatch.setattr(policies_api, "HybridMilvusStore", FakeVectorStore)
    monkeypatch.setattr(policies_api, "SummaryCacheStore", FakeSummaryStore)
    original_rmtree = shutil.rmtree
    fail_once = [True]

    def partially_remove(path, *args, **kwargs):
        if Path(path) == upload_dir and fail_once[0]:
            fail_once[0] = False
            (upload_dir / ORIGINAL_FILENAME).unlink()
            raise OSError("simulated partial removal")
        return original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(policies_api.shutil, "rmtree", partially_remove)
    first = client.delete(f"/api/v1/policies/{policy_id}", headers=_headers(login))
    assert first.status_code == 503
    assert not storage.exists(policy_id)
    assert auth_store.owns_policy(policy_id, login["user"]["id"])

    retried = client.delete(f"/api/v1/policies/{policy_id}", headers=_headers(login))
    assert retried.status_code == 200, retried.text
    assert retried.json()["upload"] is True
    assert not upload_dir.exists()
    assert not auth_store.owns_policy(policy_id, login["user"]["id"])


def test_cors_allows_authorization_header(auth_api) -> None:
    client, _, _, _ = auth_api
    response = client.options(
        "/api/v1/policies",
        headers={
            "Origin": "http://localhost:8080",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.status_code == 200
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
