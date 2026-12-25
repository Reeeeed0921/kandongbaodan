"""Per-policy filing labels persist without changing contract content or account ownership."""
import hashlib
import json
import sqlite3
import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_store
from app.api.policies import get_storage
from app.config import settings
from app.main import app
from app.services.auth_store import AuthStore
from app.services.policy_storage import PolicyStorage


@pytest.fixture()
def api(tmp_path, monkeypatch):
    storage = PolicyStorage(tmp_path / "uploads")
    store = AuthStore(tmp_path / "auth.sqlite3")
    monkeypatch.setattr(settings, "auto_ingest_on_upload", False)
    monkeypatch.setattr(settings, "parsed_dir", tmp_path / "parsed")
    headers = []
    with sqlite3.connect(store.path) as db:
        db.row_factory = sqlite3.Row
        for phone in ("13800138001", "13800138002"):
            user = store._get_or_create_user(db, phone, int(time.time()))
            token = store._create_session(db, user.id, int(time.time()))
            headers.append({"Authorization": f"Bearer {token}"})
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_auth_store] = lambda: store
    with TestClient(app) as client:
        yield client, storage, headers
    app.dependency_overrides.clear()


def upload(client, headers, data=None):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), "Fictional policy for assignment tests")
        pdf = doc.tobytes()
    return client.post("/api/v1/policies/upload-batch", headers=headers, data=data,
                       files=[("files", ("demo.pdf", pdf, "application/pdf"))])


def test_custom_relationship_roundtrip_and_source_unchanged(api):
    client, storage, (owner, other) = api
    result = upload(client, owner, {"insured_name": " 张建国 ", "insured_relationship": " 舅舅 "})
    assert result.status_code == 200, result.text
    body = result.json()
    person = {"name": "张建国", "relationship": "舅舅"}
    assert body["insured_person"] == person
    policy_id = body["policy_id"]
    path = f"/api/v1/policies/{policy_id}/insured-person"
    assert client.get(path, headers=owner).json()["insured_person"] == person
    assert client.get("/api/v1/policies", headers=owner).json()["policies"][0]["insured_person"] == person
    original = storage.read_bytes(policy_id)
    metadata_before = json.loads((storage.policy_dir(policy_id) / "metadata.json").read_text(encoding="utf-8"))
    revised = {"name": "张明", "relationship": "本人"}
    assert client.patch(path, json=revised, headers=owner).status_code == 200
    # A fresh storage object simulates reloading from disk after a process restart.
    assert PolicyStorage(storage.base_dir).read_insured_person(policy_id) == revised
    metadata_after = json.loads((storage.policy_dir(policy_id) / "metadata.json").read_text(encoding="utf-8"))
    for key in ("original_filename", "original_filenames", "uploaded_at"):
        assert metadata_before[key] == metadata_after[key]
    assert hashlib.sha256(storage.read_bytes(policy_id)).digest() == hashlib.sha256(original).digest()
    assert client.get(path).status_code == 401
    assert client.patch(path, json=person).status_code == 401
    assert client.get(path, headers=other).status_code == 404
    assert client.patch(path, json=person, headers=other).status_code == 404
    assert client.get("/api/v1/policies", headers=other).json()["policies"] == []


def test_legacy_upload_can_be_assigned_later(api):
    client, storage, (owner, _) = api
    result = upload(client, owner)
    assert result.status_code == 200
    policy_id = result.json()["policy_id"]
    assert result.json()["insured_person"] is None
    path = f"/api/v1/policies/{policy_id}/insured-person"
    # Also support policies uploaded before metadata.json existed.
    (storage.policy_dir(policy_id) / "metadata.json").unlink()
    assert client.get(path, headers=owner).json()["insured_person"] is None
    assert client.patch(path, headers=owner, json={"name": "林女士", "relationship": "监护人"}).status_code == 200
    assert client.get("/api/v1/policies", headers=owner).json()["policies"][0]["insured_person"]["relationship"] == "监护人"


@pytest.mark.parametrize("data", [
    {"insured_name": "张明"},
    {"insured_relationship": "父亲"},
    {"insured_name": " ", "insured_relationship": "父亲"},
    {"insured_name": "张明", "insured_relationship": " "},
    {"insured_name": "张" * 51, "insured_relationship": "本人"},
    {"insured_name": "张明", "insured_relationship": "友" * 21},
    {"insured_name": "张\n明", "insured_relationship": "本人"},
])
def test_invalid_assignment_rejected_before_creating_policy(api, data):
    client, storage, (owner, _) = api
    assert upload(client, owner, data).status_code == 422
    assert storage.list_policies() == []


def test_invalid_edit_preserves_previous_assignment(api):
    client, storage, (owner, _) = api
    result = upload(client, owner, {"insured_name": "张明", "insured_relationship": "朋友"})
    policy_id = result.json()["policy_id"]
    assert client.patch(f"/api/v1/policies/{policy_id}/insured-person", headers=owner,
                        json={"name": "张明", "relationship": "   "}).status_code == 422
    assert storage.read_insured_person(policy_id) == {"name": "张明", "relationship": "朋友"}
