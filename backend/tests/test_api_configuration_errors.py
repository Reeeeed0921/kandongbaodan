"""Unavailable generators produce readable CORS responses, without raw errors."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.api import policies
from app.api.auth import get_current_user, require_policy_owner
from app.services.auth_store import AuthUser


ORIGIN = "http://127.0.0.1:8080"
SAFE_MESSAGE = "大模型服务尚未配置，请检查后端 API 配置"


@pytest.fixture
def client(tmp_path):
    # No application lifespan, database, credentials, or real provider is used.
    app = FastAPI()
    app.add_middleware(CORSMiddleware, allow_origins=[ORIGIN],
                       allow_methods=["GET", "POST"], allow_headers=["Authorization"])
    app.include_router(policies.router, prefix="/api/v1")
    user = AuthUser("configuration-test-user", "00000000000")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_policy_owner] = lambda: user
    app.dependency_overrides[policies.require_analysis_payment] = lambda: user
    app.dependency_overrides[policies.get_storage] = lambda: SimpleNamespace(
        exists=lambda _: True, policy_dir=lambda _: tmp_path)
    app.dependency_overrides[policies.get_policy_history_store] = lambda: None
    with TestClient(app) as http:
        yield http


@pytest.mark.parametrize("kind", ["summary", "claim"])
@pytest.mark.parametrize("failure", ["missing_key", "missing_sdk"])
def test_configuration_failure_is_safe_503_with_cors(client, monkeypatch, kind, failure):
    generator = "DeepSeekSummaryGenerator" if kind == "summary" else "DeepSeekClaimVerificationGenerator"
    prefix = ("DEEPSEEK_API_KEY is not configured" if failure == "missing_key"
              else f"openai package is not installed; cannot use {generator}")
    private_diagnostic = "TEST_PRIVATE_DIAGNOSTIC_NEVER_RETURN"

    def unavailable():
        raise RuntimeError(prefix + ": " + private_diagnostic)

    name = "build_summary_pipeline" if kind == "summary" else "build_claim_verification_pipeline"
    monkeypatch.setattr(policies, name, unavailable)
    headers = {"Origin": ORIGIN, "Authorization": "Bearer isolated-test-session"}
    if kind == "summary":
        response = client.get("/api/v1/policies/isolated-policy/summary", headers=headers)
    else:
        response = client.post("/api/v1/policies/isolated-policy/verify-claim",
                               json={"claim": "用于测试的销售说法"}, headers=headers)
    assert response.status_code == 503
    assert response.json() == {"detail": SAFE_MESSAGE}
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert private_diagnostic not in response.text
    assert "RuntimeError" not in response.text
    assert "DEEPSEEK_API_KEY" not in response.text


@pytest.mark.parametrize("dependency,builder", [
    (policies.get_summary_pipeline, "build_summary_pipeline"),
    (policies.get_claim_pipeline, "build_claim_verification_pipeline"),
])
def test_unrelated_runtime_error_is_not_misreported_as_configuration(monkeypatch, dependency, builder):
    error = RuntimeError("unrelated internal construction failure")

    def broken():
        raise error

    monkeypatch.setattr(policies, builder, broken)
    with pytest.raises(RuntimeError) as raised:
        dependency()
    assert raised.value is error
