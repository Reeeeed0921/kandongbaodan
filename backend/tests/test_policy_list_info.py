"""List metadata is cached, owner-filtered and never generates analysis."""
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.api.auth import get_auth_store
from app.api.policies import get_storage, get_summary_cache
from app.config import settings
from app.main import app
from app.schemas.summary import PolicySummaryResult
from app.services.auth_store import AuthStore
from app.services.policy_ingestion import write_status
from app.services.policy_list_info import policy_list_summary_info
from app.services.policy_storage import ORIGINAL_FILENAME, PolicyStorage
from app.services.summary_pipeline import SummaryCacheStore


def result(policy_id="p1", *, insurer_status="found", type_value="critical_illness"):
    missing = {"status": "not_found", "value": None}
    citation = {"evidence_id": "E1", "page_start": 1, "page_end": 1,
                "chunk_id": f"{policy_id}-c1", "text": "保险人：测试保险公司。重大疾病保险。"}
    return PolicySummaryResult.model_validate({
        "policy_id": policy_id,
        "basic_info": {
            "product_name": missing,
            "insurer": {"status": insurer_status, "value": "测试保险公司" if insurer_status == "found" else None,
                        "explanation": "需核对" if insurer_status != "not_found" else "", "citations": [citation]},
            "insurance_type": {"status": "found", "value": type_value, "citations": [citation]},
        },
        "payment": {key: missing for key in ("premium", "payment_period", "payment_frequency")},
        "coverage_periods": {key: missing for key in ("insurance_period", "waiting_period", "grace_period", "cooling_off_period")},
        "surrender": {key: missing for key in ("rule", "cash_value", "cooling_off_effect")},
    })


def test_reads_only_confirmed_fields_and_does_not_write_cache(tmp_path):
    cache = SummaryCacheStore(tmp_path)
    cache.write("p1", result())
    before = cache.path("p1").read_bytes()
    info = policy_list_summary_info("p1", "ready", cache)
    assert info == {"status": "available", "insurer": {"status": "found", "value": "测试保险公司"},
                    "insurance_type": {"status": "found", "value": "critical_illness"}}
    assert cache.path("p1").read_bytes() == before
    assert "citations" not in json.dumps(info)


@pytest.mark.parametrize("state,expected", [("uploaded", "pending"), ("processing", "pending"), ("failed", "unavailable")])
def test_incomplete_policies_do_not_borrow_previous_summary(tmp_path, monkeypatch, state, expected):
    cache = SummaryCacheStore(tmp_path)
    monkeypatch.setattr(cache, "read", lambda _: pytest.fail("Incomplete policy must not read a stale summary"))
    assert policy_list_summary_info("p1", state, cache) == {"status": expected}


def test_missing_corrupt_incompatible_and_wrong_policy_cache_are_distinct(tmp_path):
    cache = SummaryCacheStore(tmp_path)
    assert policy_list_summary_info("p1", "ready", cache) == {"status": "not_generated"}
    cache.path("p1").write_text("{broken", encoding="utf-8")
    assert policy_list_summary_info("p1", "ready", cache) == {"status": "unavailable"}
    cache.write("p1", result("another-policy"))
    assert policy_list_summary_info("p1", "ready", cache) == {"status": "unavailable"}
    cache.write("p1", result())
    payload = json.loads(cache.path("p1").read_text(encoding="utf-8"))
    payload["schema_version"] = 1
    cache.path("p1").write_text(json.dumps(payload), encoding="utf-8")
    assert policy_list_summary_info("p1", "ready", cache) == {"status": "unavailable"}


@pytest.mark.parametrize("status", ["not_found", "unclear", "missing_material", "check_failed"])
def test_unconfirmed_insurer_remains_unconfirmed(tmp_path, status):
    cache = SummaryCacheStore(tmp_path)
    cache.write("p1", result(insurer_status=status))
    info = policy_list_summary_info("p1", "ready", cache)
    assert info["insurer"] == {"status": status, "value": None}
    assert info["insurance_type"]["value"] == "critical_illness"


def test_invalid_found_field_or_unknown_type_does_not_look_confirmed(tmp_path):
    cache = SummaryCacheStore(tmp_path)
    summary = result(type_value="invented_type")
    summary.basic_info.insurer.citations = []
    cache.write("p1", summary)
    info = policy_list_summary_info("p1", "ready", cache)
    assert info["insurer"] == {"status": "check_failed", "value": None}
    assert info["insurance_type"] == {"status": "unclear", "value": None}


def test_list_filters_ownership_before_cache_read_and_has_no_generation(tmp_path, monkeypatch):
    storage = PolicyStorage(tmp_path / "uploads")
    auth = AuthStore(tmp_path / "auth.sqlite3")
    cache = SummaryCacheStore(tmp_path / "summaries")
    monkeypatch.setattr(settings, "parsed_dir", tmp_path / "parsed")
    with sqlite3.connect(auth.path) as db:
        user = auth._get_or_create_user(db, "13800138001", int(time.time()))
        token = auth._create_session(db, user.id, int(time.time()))
    for policy_id in ("p1", "broken", "foreign"):
        directory = storage.policy_dir(policy_id)
        directory.mkdir(parents=True)
        (directory / ORIGINAL_FILENAME).write_bytes(b"%PDF-1.4\n%%EOF")
        storage.save_metadata(policy_id, [f"{policy_id}.pdf"])
        write_status(policy_id, "ready", "ready")
        if policy_id != "foreign":
            auth.bind_policy(policy_id, user.id)
    cache.write("p1", result())
    cache.path("broken").write_text("invalid json", encoding="utf-8")
    reads = []
    original_read = cache.read
    def tracked_read(policy_id):
        reads.append(policy_id)
        assert policy_id != "foreign"
        return original_read(policy_id)
    monkeypatch.setattr(cache, "read", tracked_read)
    # Listing must not instantiate the generation pipeline at all.
    from app.api import policies as policies_api
    monkeypatch.setattr(policies_api, "build_summary_pipeline", lambda: pytest.fail("List triggered generation"))
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_auth_store] = lambda: auth
    app.dependency_overrides[get_summary_cache] = lambda: cache
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/policies").status_code == 401
            response = client.get("/api/v1/policies", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        policies = {item["policy_id"]: item for item in response.json()["policies"]}
        assert set(policies) == {"p1", "broken"}
        assert policies["p1"]["summary_info"]["insurer"]["value"] == "测试保险公司"
        assert policies["broken"]["summary_info"] == {"status": "unavailable"}
        assert set(reads) == {"p1", "broken"}
    finally:
        app.dependency_overrides.clear()
