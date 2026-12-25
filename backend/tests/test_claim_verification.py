"""Phase 9.7 — Claim Verification 单元测试。

默认全部 mock / fake，严禁真实调用 DeepSeek / SiliconFlow。
真实 smoke 由 KDBD_CLAIM_VERIFY_SMOKE=1 gate（需两个 key，不在此运行）。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm.claim_base import ClaimVerificationError, ClaimVerificationGenerator
from app.llm.claim_deepseek import DeepSeekClaimVerificationGenerator
from app.schemas.claim import (
    MAX_CLAIM_LENGTH,
    ClaimCitation,
    ClaimType,
    ClaimVerificationRequest,
    ClaimVerificationResult,
    ClaimVerdict,
    ReasonCode,
    validate_verdict_consistency,
)
from app.schemas.evidence import EvidenceItem, EvidencePack


# ---------------- helpers ----------------


def _pack(n: int = 3) -> EvidencePack:
    evs = [
        EvidenceItem(
            evidence_id=f"E{i}",
            chunk_id=f"p-c{i:05d}",
            policy_id="p",
            source_file="original.pdf",
            page_start=i,
            page_end=i,
            text=f"证据{i}",
            retrieval_rank=i,
            rerank_rank=i,
        )
        for i in range(1, n + 1)
    ]
    return EvidencePack(policy_id="p", query="q", evidence_count=n, evidences=evs)


class _FakeGenerator(ClaimVerificationGenerator):
    """确定性 fake，供 pipeline/API 测试。"""

    def __init__(self, result=None, error=False):
        self._result = result
        self._error = error
        self.calls = 0

    @property
    def name(self):
        return "fake-claim"

    def verify(self, claim, pack):
        self.calls += 1
        if self._error:
            raise ClaimVerificationError("boom")
        if self._result is not None:
            return self._result
        return ClaimVerificationResult(
            policy_id=pack.policy_id,
            claim=claim,
            claim_type=ClaimType.OTHER,
            verdict=ClaimVerdict.NOT_FOUND,
            reason_codes=[],
            explanation="x",
            conditions=[],
            citation_ids=[],
            citations=[],
        )


# ---------------- Enum ----------------


def test_claim_verdict_valid_values():
    for v in [
        "supported", "supported_with_conditions", "partially_supported",
        "contradicted", "not_found", "unclear", "not_verifiable",
    ]:
        assert ClaimVerdict(v).value == v


def test_claim_verdict_invalid_rejected():
    with pytest.raises(ValueError):
        ClaimVerdict("supported!")


def test_claim_type_valid_invalid():
    assert ClaimType("coverage").value == "coverage"
    with pytest.raises(ValueError):
        ClaimType("not_a_type")


def test_claim_type_cooling_off_period_valid():
    """Phase 9.7 收尾新增：犹豫期/冷静期/free-look period。"""
    assert ClaimType("cooling_off_period").value == "cooling_off_period"
    # 非法值仍 reject（回归既有断言）
    with pytest.raises(ValueError):
        ClaimType("cooling-off-period")


def test_generator_cooling_off_period_valid():
    g = _gen()
    raw = (
        '{"claim_type":"cooling_off_period","verdict":"supported",'
        '"explanation":"合同明确犹豫期天数","citation_ids":["E1"]}'
    )
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok and r.claim_type == ClaimType.COOLING_OFF_PERIOD


def test_reason_code_valid_invalid():
    assert ReasonCode("waiting_period").value == "waiting_period"
    with pytest.raises(ValueError):
        ReasonCode("bogus")


# ---------------- Schema ----------------


def test_request_empty_claim_rejected():
    with pytest.raises(Exception):
        ClaimVerificationRequest(claim="   ")


def test_request_overlong_claim_rejected():
    with pytest.raises(Exception):
        ClaimVerificationRequest(claim="x" * (MAX_CLAIM_LENGTH + 1))


def test_request_max_length_ok():
    ClaimVerificationRequest(claim="x" * MAX_CLAIM_LENGTH)


def test_citation_schema_roundtrip():
    c = ClaimCitation(evidence_id="E1", chunk_id="c1", page_start=1, page_end=1, text="t")
    assert c.evidence_id == "E1"


# ---------------- Verdict 一致性 ----------------


def test_supported_without_citation_rejected():
    p = validate_verdict_consistency(ClaimVerdict.SUPPORTED, 0, [], "x", True)
    assert any("citation" in x for x in p)


def test_supported_with_conditions_needs_conditions():
    p = validate_verdict_consistency(
        ClaimVerdict.SUPPORTED_WITH_CONDITIONS, 1, [], "x", True
    )
    assert any("conditions" in x for x in p)


def test_contradicted_needs_citation():
    p = validate_verdict_consistency(ClaimVerdict.CONTRADICTED, 0, [], "x", True)
    assert any("citation" in x for x in p)


def test_unclear_without_evidence_rejected():
    p = validate_verdict_consistency(ClaimVerdict.UNCLEAR, 1, [], "x", False)
    assert any("not_found" in x for x in p)


def test_not_verifiable_no_citation_allowed():
    p = validate_verdict_consistency(ClaimVerdict.NOT_VERIFIABLE, 0, [], "x", False)
    assert p == []


def test_not_found_empty_citation_allowed():
    p = validate_verdict_consistency(ClaimVerdict.NOT_FOUND, 0, [], "x", True)
    assert p == []


def test_partially_supported_needs_explanation():
    p = validate_verdict_consistency(ClaimVerdict.PARTIALLY_SUPPORTED, 1, [], "短", True)
    assert any("explanation" in x for x in p)


# ---------------- Generator：合法 / 非法 JSON ----------------


def _gen(api_key="dummy-key-not-real", **kwargs):
    return DeepSeekClaimVerificationGenerator(api_key=api_key, **kwargs)


def test_generator_valid_json_builds_result():
    g = _gen()
    raw = (
        '{"claim_type":"surrender","verdict":"contradicted",'
        '"reason_codes":["cash_value","surrender_rule"],'
        '"explanation":"犹豫期后退保只能退回现金价值，会有损失。",'
        '"conditions":[],"citation_ids":["E1"]}'
    )
    r, ok = g._validate_and_build(raw, "退保拿回本金", _pack())
    assert ok
    assert r.verdict == ClaimVerdict.CONTRADICTED
    assert r.claim_type == ClaimType.SURRENDER
    assert set(r.reason_codes) == {ReasonCode.CASH_VALUE, ReasonCode.SURRENDER_RULE}
    # citation 由后端映射：page/chunk_id/text 来自 pack
    assert r.citations[0].chunk_id == "p-c00001"
    assert r.citations[0].page_start == 1


def test_claim_deepseek_flash_json_request_disables_thinking(monkeypatch):
    import app.llm.claim_deepseek as module

    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: fake_client)
    gen = module.DeepSeekClaimVerificationGenerator(model="deepseek-flash", api_key="fake-test-key")

    assert gen._call_api("测试说法", "测试证据") == "{}"
    assert captured["model"] == "deepseek-flash"
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["extra_body"] == {"thinking": {"type": "disabled"}}


def test_generator_malformed_json_invalid():
    g = _gen()
    r, ok = g._validate_and_build("not json", "c", _pack())
    assert not ok and r is None


def test_generator_unknown_verdict_invalid():
    g = _gen()
    raw = '{"claim_type":"other","verdict":"bogus","explanation":"x","citation_ids":[]}'
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert not ok


def test_generator_invalid_citation_id_invalid():
    g = _gen()
    raw = '{"claim_type":"other","verdict":"supported","explanation":"x","citation_ids":["E99"]}'
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert not ok


def test_generator_duplicate_citation_deduped():
    g = _gen()
    raw = '{"claim_type":"other","verdict":"supported","explanation":"x","citation_ids":["E1","E1"]}'
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok
    assert r.citation_ids == ["E1"]


def test_generator_invalid_reason_code_invalid():
    g = _gen()
    raw = '{"claim_type":"other","verdict":"supported","reason_codes":["bogus"],"explanation":"x","citation_ids":["E1"]}'
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert not ok


def test_generator_not_verifiable_no_citation_ok():
    g = _gen()
    raw = '{"claim_type":"other","verdict":"not_verifiable","explanation":"这是主观价值判断","citation_ids":[]}'
    r, ok = g._validate_and_build(raw, "最划算", _pack())
    assert ok and r.verdict == ClaimVerdict.NOT_VERIFIABLE


def test_generator_retry_then_success(monkeypatch):
    g = _gen()
    calls = {"n": 0}

    def fake_call(claim, context):
        calls["n"] += 1
        if calls["n"] == 1:
            return "garbage not json"
        return (
            '{"claim_type":"other","verdict":"supported",'
            '"explanation":"x","citation_ids":["E1"]}'
        )

    monkeypatch.setattr(g, "_call_api", fake_call)
    r = g.verify("c", _pack())
    assert r.verdict == ClaimVerdict.SUPPORTED
    assert calls["n"] == 2
    assert g.structured_retry_count == 1


def test_generator_retry_still_fails(monkeypatch):
    g = _gen(max_retries=1)

    def fake_call(claim, context):
        return "always garbage"

    monkeypatch.setattr(g, "_call_api", fake_call)
    with pytest.raises(ClaimVerificationError):
        g.verify("c", _pack())


def test_generator_no_evidence_short_circuits_not_found():
    g = _gen()
    r = g.verify("c", _pack(0))
    assert r.verdict == ClaimVerdict.NOT_FOUND
    assert r.reason_codes == [ReasonCode.MISSING_EVIDENCE]
    assert g.llm_call_count == 0  # 不调 LLM


# ---------------- Pipeline（FakeRetriever / FakeReranker / FakeGenerator）----------------


def test_pipeline_metadata_not_lost():
    from app.schemas.retrieval import RerankedResult, RetrievalResult
    from app.services.claim_pipeline import ClaimVerificationPipeline
    from app.services.retrieval_pipeline import RetrievalPipeline

    class FakeRetriever:
        def retrieve(self, policy_id, query, top_k=10, mode="dense"):
            return [
                RetrievalResult(
                    chunk_id=f"c{i}", policy_id=policy_id, text=f"t{i}",
                    page_start=i, page_end=i, score=0.9, rank=i, source_file="original.pdf",
                )
                for i in range(3)
            ]

    class FakeReranker:
        def rerank(self, query, candidates, top_k=None):
            return [
                RerankedResult(
                    chunk_id=c.chunk_id, policy_id=c.policy_id, text=c.text,
                    page_start=c.page_start, page_end=c.page_end, source_file=c.source_file,
                    retrieval_score=c.score, retrieval_rank=c.rank,
                    reranker_score=1.0, rerank_rank=c.rank,
                )
                for c in candidates[:top_k]
            ]

    result = ClaimVerificationResult(
        policy_id="P", claim="c", claim_type=ClaimType.SURRENDER,
        verdict=ClaimVerdict.CONTRADICTED,
        reason_codes=[ReasonCode.CASH_VALUE], explanation="退保只退现金价值",
        conditions=[], citation_ids=[], citations=[],
    )
    gen = _FakeGenerator(result=result)
    pipe = ClaimVerificationPipeline(
        retrieval=RetrievalPipeline(retriever=FakeRetriever(), reranker=FakeReranker()),
        generator=gen,
    )
    out = pipe.verify_claim("P", "退保拿回本金")
    assert out.policy_id == "P"
    assert out.verdict == ClaimVerdict.CONTRADICTED
    assert gen.calls == 1
    # evidence pack 已构建（metadata 不丢）
    assert pipe.last_pack is not None and pipe.last_pack.policy_id == "P"


# ---------------- API ----------------


class _FakeResultPipeline:
    """返回固定 result 或抛受控错误的假 pipeline。"""

    def __init__(self, result=None, error=False):
        self._result = result
        self._error = error

    def verify_claim(self, policy_id, claim):
        if self._error:
            raise ClaimVerificationError("invalid structured output")
        return self._result


class _FakeStorage:
    """假 storage：只控制 exists() 返回值，隔离 existence 语义（不碰真实磁盘）。"""

    def __init__(self, exists: bool = True):
        self._exists = exists

    def exists(self, policy_id: str) -> bool:
        return self._exists

    def policy_dir(self, policy_id):
        from pathlib import Path
        return Path(__file__).parent / '_no_pdf_fixture' / policy_id


def _override(app, *, pipeline=None, storage_exists=None):
    """临时覆盖 get_claim_pipeline / get_storage 依赖；返回一个清理函数。"""
    from app.api.policies import get_claim_pipeline, get_storage

    if pipeline is not None:
        app.dependency_overrides[get_claim_pipeline] = lambda: pipeline
    if storage_exists is not None:
        app.dependency_overrides[get_storage] = lambda: _FakeStorage(storage_exists)

    def _clear():
        app.dependency_overrides.pop(get_claim_pipeline, None)
        app.dependency_overrides.pop(get_storage, None)

    return _clear


def test_api_verify_claim_success(_legacy_api_test_identity):
    from fastapi.testclient import TestClient

    from app.main import app

    # Successful replies are persisted in policy history, which requires a real
    # ownership row even when the retrieval and generation pipeline is faked.
    auth_store, user = _legacy_api_test_identity
    auth_store.bind_policy("pingan_1810", user.id)

    result = ClaimVerificationResult(
        policy_id="pingan_1810", claim="退保拿回本金",
        claim_type=ClaimType.SURRENDER, verdict=ClaimVerdict.CONTRADICTED,
        reason_codes=[ReasonCode.CASH_VALUE], explanation="退保只退现金价值",
        conditions=[], citation_ids=[], citations=[],
    )

    clear = _override(app, pipeline=_FakeResultPipeline(result), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.post("/api/v1/policies/pingan_1810/verify-claim", json={"claim": "退保拿回本金"})
        assert r.status_code == 200
        body = r.json()
        assert body["verdict"] == "contradicted"
        assert body["claim_type"] == "surrender"
    finally:
        clear()


def test_api_verify_claim_empty_claim_422():
    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeResultPipeline(None), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.post("/api/v1/policies/pingan_1810/verify-claim", json={"claim": "   "})
        assert r.status_code == 422
    finally:
        clear()


def test_api_verify_claim_controlled_generator_failure_502():
    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeResultPipeline(error=True), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.post("/api/v1/policies/pingan_1810/verify-claim", json={"claim": "x"})
        assert r.status_code == 502
    finally:
        clear()


# ---------------- Synthetic verdict 路径（item B）----------------
# 真实 18-claim 数据集不含 partially_supported / unclear（这是允许的），
# 但合成单测必须明确覆盖它们的 schema / consistency 路径，以及 not_found != contradicted。


def test_generator_partially_supported_valid():
    g = _gen()
    raw = (
        '{"claim_type":"benefit_amount","verdict":"partially_supported",'
        '"reason_codes":["coverage_scope"],'
        '"explanation":"该说法只覆盖其中一部分情形，其余情形合同未予支持。",'
        '"conditions":[],"citation_ids":["E1"]}'
    )
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok and r is not None
    assert r.verdict == ClaimVerdict.PARTIALLY_SUPPORTED


def test_generator_unclear_valid():
    g = _gen()
    raw = (
        '{"claim_type":"coverage","verdict":"unclear",'
        '"reason_codes":[],'
        '"explanation":"现有证据不足以下确定结论。",'
        '"conditions":[],"citation_ids":["E1"]}'
    )
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok and r.verdict == ClaimVerdict.UNCLEAR


def test_generator_unclear_without_evidence_invalid():
    """unclear 必须有相关 evidence；一点证据都没有应判 not_found。"""
    g = _gen()
    raw = '{"claim_type":"coverage","verdict":"unclear","explanation":"x","citation_ids":[]}'
    r, ok = g._validate_and_build(raw, "c", _pack(0))
    assert not ok and r is None


def test_generator_supported_with_conditions_valid():
    g = _gen()
    raw = (
        '{"claim_type":"benefit_amount","verdict":"supported_with_conditions",'
        '"reason_codes":["waiting_period"],'
        '"explanation":"主要说法成立，但需经过等待期。",'
        '"conditions":["需经过合同约定的等待期"],"citation_ids":["E1"]}'
    )
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok and r.verdict == ClaimVerdict.SUPPORTED_WITH_CONDITIONS
    assert r.conditions == ["需经过合同约定的等待期"]


def test_generator_not_found_with_evidence_no_citation_is_not_contradicted():
    """not_found：有 evidence 但无 citation 合法，且绝不自动变 contradicted。"""
    g = _gen()
    raw = (
        '{"claim_type":"other","verdict":"not_found",'
        '"reason_codes":["missing_evidence"],'
        '"explanation":"在当前合同证据中未找到足够依据支持或反驳该说法。",'
        '"conditions":[],"citation_ids":[]}'
    )
    r, ok = g._validate_and_build(raw, "c", _pack())
    assert ok and r.verdict == ClaimVerdict.NOT_FOUND


def test_not_found_needs_no_citation_but_contradicted_does():
    """显式区分 not_found != contradicted：前者无 citation 合法，后者必须有。"""
    assert validate_verdict_consistency(ClaimVerdict.NOT_FOUND, 0, [], "x", True) == []
    assert any(
        "citation" in p
        for p in validate_verdict_consistency(ClaimVerdict.CONTRADICTED, 0, [], "x", True)
    )


# ---------------- API：404 / 409（item 3：existence + readiness 统一语义）----------------


def test_api_verify_claim_nonexistent_policy_404():
    """policy 不存在（格式合法）→ 404。"""
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeResultPipeline(None), storage_exists=False)
    try:
        c = TestClient(app)
        r = c.post(f"/api/v1/policies/{uuid.uuid4()}/verify-claim", json={"claim": "x"})
        assert r.status_code == 404
    finally:
        clear()


def test_api_verify_claim_not_ready_409(monkeypatch):
    """policy 存在但未 ready（status != ready）→ 409，且不进入 pipeline。"""
    import uuid

    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "require_ready_for_ask", True)
    clear = _override(app, pipeline=_FakeResultPipeline(None), storage_exists=True)
    try:
        c = TestClient(app)
        # storage.exists=True 但 read_ingest_status 返回 uploaded（!= ready）→ 409
        r = c.post(f"/api/v1/policies/{uuid.uuid4()}/verify-claim", json={"claim": "x"})
        assert r.status_code == 409
        assert r.json()["detail"]["message"] == "Policy is not ready for questions."
    finally:
        clear()


def _stub_rag():
    class _StubRag:
        def ask(self, policy_id, query):
            raise AssertionError("should not be called (guard 应在进入 RAG 前返回)")

    return _StubRag()


def test_api_ask_nonexistent_policy_404():
    """policy 不存在（格式合法）→ /ask 返回 404。"""
    import uuid

    from fastapi.testclient import TestClient

    from app.api.policies import get_rag_pipeline, get_storage
    from app.main import app

    app.dependency_overrides[get_rag_pipeline] = _stub_rag
    app.dependency_overrides[get_storage] = lambda: _FakeStorage(False)
    try:
        c = TestClient(app)
        r = c.post(f"/api/v1/policies/{uuid.uuid4()}/ask", json={"query": "x"})
        assert r.status_code == 404
    finally:
        app.dependency_overrides.pop(get_rag_pipeline, None)
        app.dependency_overrides.pop(get_storage, None)


def test_api_ask_not_ready_409(monkeypatch):
    """policy 存在但未 ready → /ask 返回 409。"""
    import uuid

    from fastapi.testclient import TestClient

    from app.api.policies import get_rag_pipeline, get_storage
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "require_ready_for_ask", True)
    app.dependency_overrides[get_rag_pipeline] = _stub_rag
    app.dependency_overrides[get_storage] = lambda: _FakeStorage(True)
    try:
        c = TestClient(app)
        r = c.post(f"/api/v1/policies/{uuid.uuid4()}/ask", json={"query": "x"})
        assert r.status_code == 409
        assert r.json()["detail"]["message"] == "Policy is not ready for questions."
    finally:
        app.dependency_overrides.pop(get_rag_pipeline, None)
        app.dependency_overrides.pop(get_storage, None)
