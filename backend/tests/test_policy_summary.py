"""Phase 9.8 — Policy Summary 单元测试。

默认全部 fake/mock，严禁真实调用 DeepSeek / SiliconFlow。
真实 smoke 由 KDBD_POLICY_SUMMARY_SMOKE=1 gate（需两个 key，不在此运行）。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm.summary_base import SummaryGenerationError
from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.summary import (
    SUMMARY_SCHEMA_VERSION,
    AttentionItem,
    AttentionType,
    BasicInfo,
    CoveragePeriods,
    InsuranceType,
    Payment,
    PolicySummaryResult,
    SummaryCacheEntry,
    SummaryFact,
    SummaryFactStatus,
    SummaryItem,
    Surrender,
    resolve_citations,
    validate_fact,
)


# ---------------- helpers ----------------


def _fact(status="found", value="v", explanation="", citation_ids=None):
    return SummaryFact(
        status=SummaryFactStatus(status),
        value=value,
        explanation=explanation,
        citation_ids=citation_ids or [],
        citations=[],
    )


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


def _sample_result(policy_id: str = "p") -> PolicySummaryResult:
    return PolicySummaryResult(
        policy_id=policy_id,
        basic_info=BasicInfo(
            product_name=_fact(value="金典人生重大疾病保险", citation_ids=["E1"]),
            insurer=_fact(value="太平洋人寿", citation_ids=["E1"]),
            insurance_type=_fact(value="critical_illness", citation_ids=["E2"]),
        ),
        payment=Payment(
            premium=_fact(status="not_found", value=None),
            payment_period=_fact(value="趸交/期交", citation_ids=["E3"]),
            payment_frequency=_fact(status="not_found", value=None),
        ),
        coverage_periods=CoveragePeriods(
            insurance_period=_fact(value="终身", citation_ids=["E4"]),
            waiting_period=_fact(value="90日", citation_ids=["E5"]),
            grace_period=_fact(status="not_found", value=None),
            cooling_off_period=_fact(value="15日", citation_ids=["E6"]),
        ),
        major_coverages=[
            SummaryItem(title="重大疾病保险金", summary="确诊重疾给付", citation_ids=["E2"]),
        ],
        major_exclusions=[
            SummaryItem(title="责任免除", summary="故意犯罪等不赔", citation_ids=["E7"]),
        ],
        surrender=Surrender(
            rule=_fact(value="犹豫期后退现金价值", citation_ids=["E8"]),
            cash_value=_fact(status="unclear", value=None, explanation="无具体现金价值表"),
            cooling_off_effect=_fact(value="犹豫期内可解除", citation_ids=["E6"]),
        ),
        attention_items=[
            AttentionItem(
                type=AttentionType.WAITING_PERIOD,
                title="等待期",
                explanation="等待期内部分责任不承担",
                citation_ids=["E5"],
            ),
        ],
    )


class _FakeGenerator:
    def __init__(self, result=None, error=False):
        self._result = result
        self._error = error
        self.calls = 0

    @property
    def name(self):
        return "fake-summary"

    @property
    def llm_call_count(self):
        return 0

    def generate(self, policy_id, pack):
        self.calls += 1
        if self._error:
            raise SummaryGenerationError("boom")
        return self._result or _sample_result(policy_id)


class _FakeRetrieval:
    def __init__(self, results=None):
        self._results = results or []
        self.calls = 0

    def retrieve_reranked(self, policy_id, query, mode="hybrid", top_k=None):
        self.calls += 1
        return self._results


# ---------------- SummaryFact 校验 ----------------


def test_validate_fact_found_needs_value_and_citation():
    problems = validate_fact(_fact(status="found", value=None, citation_ids=[]))
    assert any("value" in p for p in problems)
    assert any("citation" in p for p in problems)


def test_validate_fact_not_found_forbids_value():
    problems = validate_fact(_fact(status="not_found", value="¥10000"))
    assert any("null" in p or "禁止脑补" in p for p in problems)


def test_validate_fact_not_found_null_ok():
    assert validate_fact(_fact(status="not_found", value=None)) == []


def test_validate_fact_unclear_needs_explanation():
    problems = validate_fact(_fact(status="unclear", value=None, explanation=""))
    assert any("explanation" in p for p in problems)


def test_validate_fact_not_applicable_ok():
    assert validate_fact(_fact(status="not_applicable", value=None)) == []


# ---------------- citation 映射 ----------------


def test_resolve_citations_valid_mapping():
    ids, citations, ok = resolve_citations(["E1", "E3"], {e.evidence_id: e for e in _pack().evidences})
    assert ok and ids == ["E1", "E3"]
    assert citations[0].chunk_id == "p-c00001"
    assert citations[0].page_start == 1


def test_resolve_citations_invalid_e99():
    _, _, ok = resolve_citations(["E99"], {e.evidence_id: e for e in _pack().evidences})
    assert not ok


def test_resolve_citations_duplicate_deduped():
    ids, _, ok = resolve_citations(["E1", "E1"], {e.evidence_id: e for e in _pack().evidences})
    assert ok and ids == ["E1"]


def test_resolve_citations_bad_format():
    _, _, ok = resolve_citations(["E1", "x"], {e.evidence_id: e for e in _pack().evidences})
    assert not ok


# ---------------- Generator 解析 ----------------


def _gen(api_key="dummy-key-not-real"):
    from app.llm.summary_deepseek import DeepSeekSummaryGenerator

    return DeepSeekSummaryGenerator(api_key=api_key)


def _fact_json(status, value=None, explanation="", citation_ids=None):
    d = {"status": status, "explanation": explanation, "citation_ids": citation_ids or []}
    if value is not None:
        d["value"] = value
    return d


def _full_json():
    f_found = _fact_json("found", "v", "", ["E1"])
    f_notfound = _fact_json("not_found")
    data = {
        "basic_info": {
            "product_name": f_found,
            "insurer": f_found,
            "insurance_type": _fact_json("found", "critical_illness", "", ["E1"]),
        },
        "payment": {
            "premium": f_notfound,
            "payment_period": f_found,
            "payment_frequency": f_notfound,
        },
        "coverage_periods": {
            "insurance_period": f_found,
            "waiting_period": f_found,
            "grace_period": f_notfound,
            "cooling_off_period": f_found,
        },
        "major_coverages": [{"title": "t", "summary": "s", "conditions": [], "citation_ids": ["E1"]}],
        "major_exclusions": [{"title": "t", "summary": "s", "citation_ids": ["E1"]}],
        "surrender": {
            "rule": f_found,
            "cash_value": _fact_json("unclear", None, "无现金价值表"),
            "cooling_off_effect": f_found,
        },
        "attention_items": [
            {"type": "waiting_period", "title": "t", "explanation": "e", "citation_ids": ["E1"]}
        ],
    }

    data["roles"] = {
        name: _fact_json("missing_material", explanation="请补充个人保险单及主险合同")
        for name in ("main_policyholder", "main_insured", "rider_insured", "waived_contracts")
    }
    def quotes(value):
        if isinstance(value, dict):
            if "citation_ids" in value:
                value["evidence_quotes"] = [
                    {"evidence_id": eid, "quote": "证据" + eid[1:]}
                    for eid in value["citation_ids"]
                ]
            else:
                for child in value.values():
                    quotes(child)
        elif isinstance(value, list):
            for child in value:
                quotes(child)
    quotes(data)
    return data


def test_generator_valid_builds_result():
    g = _gen()
    import json

    r, ok = g._validate_and_build(json.dumps(_full_json()), "p", _pack(3))
    assert ok and r is not None
    assert r.basic_info.product_name.value == "v"
    assert r.payment.premium.status == SummaryFactStatus.NOT_FOUND
    assert r.payment.premium.value is None
    assert r.basic_info.insurance_type.value == "critical_illness"


def test_summary_deepseek_flash_json_request_disables_thinking(monkeypatch):
    import app.llm.summary_deepseek as module

    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
        )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: fake_client)
    gen = module.DeepSeekSummaryGenerator(model="deepseek-flash", api_key="fake-test-key")

    assert gen._call_api("测试证据") == "{}"
    assert captured["model"] == "deepseek-flash"
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["extra_body"] == {"thinking": {"type": "disabled"}}


def test_generator_not_found_with_value_rejected():
    g = _gen()
    import json

    d = _full_json()
    d["payment"]["premium"] = _fact_json("not_found", "¥10000")  # 禁止脑补
    r, ok = g._validate_and_build(json.dumps(d), "p", _pack(3))
    assert not ok


def test_generator_malformed_json_invalid():
    g = _gen()
    r, ok = g._validate_and_build("not json", "p", _pack(3))
    assert not ok and r is None


def test_generator_unknown_insurance_type_invalid():
    g = _gen()
    import json

    d = _full_json()
    d["basic_info"]["insurance_type"] = _fact_json("found", "not_a_type", "", ["E1"])
    r, ok = g._validate_and_build(json.dumps(d), "p", _pack(3))
    assert not ok


def test_generator_item_without_citation_rejected():
    g = _gen()
    import json

    d = _full_json()
    d["major_coverages"][0]["citation_ids"] = []
    r, ok = g._validate_and_build(json.dumps(d), "p", _pack(3))
    assert not ok


def test_generator_citation_mapped_from_pool():
    g = _gen()
    import json

    r, ok = g._validate_and_build(json.dumps(_full_json()), "p", _pack(3))
    assert ok
    # citation 由后端映射：page/chunk 来自 pack
    c = r.basic_info.product_name.citations[0]
    assert c.chunk_id == "p-c00001" and c.page_start == 1


# ---------------- Pipeline（multi-topic retrieval + dedup + generator）----------------


def _reranked(n=3, start=1):
    from app.schemas.retrieval import RerankedResult

    return [
        RerankedResult(
            chunk_id=f"c{start + i}",
            policy_id="P",
            text=f"t{start + i}",
            page_start=start + i,
            page_end=start + i,
            source_file="original.pdf",
            retrieval_score=0.9,
            retrieval_rank=i + 1,
            reranker_score=1.0,
            rerank_rank=i + 1,
        )
        for i in range(n)
    ]


def test_pipeline_multi_topic_retrieval_and_dedup():
    from app.services.summary_pipeline import SummaryPipeline

    # 两个 topic 命中相同 chunk，验证去重
    ret = _FakeRetrieval(results=_reranked(3, start=1) + _reranked(2, start=1))  # 重叠 c1,c2
    gen = _FakeGenerator()
    pipe = SummaryPipeline(require_source=False, retrieval=ret, generator=gen, cache=None, topic_top_k=3)
    result = pipe.generate("P")
    assert gen.calls == 1
    assert result.policy_id == "P"
    # 去重后证据池不含重复 chunk_id
    assert pipe.last_pool is not None
    chunk_ids = [e.chunk_id for e in pipe.last_pool.evidences]
    assert len(chunk_ids) == len(set(chunk_ids))
    from app.services.summary_pipeline import SUMMARY_TOPICS
    assert ret.calls == len(SUMMARY_TOPICS)


def test_pipeline_metadata_preserved():
    from app.services.summary_pipeline import SummaryPipeline

    ret = _FakeRetrieval(results=_reranked(2, start=1))
    pipe = SummaryPipeline(require_source=False, retrieval=ret, generator=_FakeGenerator(), cache=None, topic_top_k=2)
    pipe.generate("P")
    assert pipe.last_pool.evidences[0].policy_id == "P"


# ---------------- Cache ----------------


def test_cache_first_generate_then_reuse(tmp_path):
    from app.services.summary_pipeline import SummaryCacheStore, SummaryPipeline

    ret = _FakeRetrieval(results=_reranked(1, start=1))
    gen = _FakeGenerator()
    cache = SummaryCacheStore(tmp_path)
    pipe = SummaryPipeline(require_source=False, retrieval=ret, generator=gen, cache=cache, topic_top_k=1)

    _, _, _, from_cache_1 = pipe.generate_or_get("P")
    assert from_cache_1 is False
    assert gen.calls == 1

    _, _, _, from_cache_2 = pipe.generate_or_get("P")
    assert from_cache_2 is True
    assert gen.calls == 1  # 未再次生成


def test_cache_schema_version_mismatch_regenerates(tmp_path):
    from app.services.summary_pipeline import SummaryCacheStore, SummaryPipeline

    ret = _FakeRetrieval(results=_reranked(1, start=1))
    gen = _FakeGenerator()
    cache = SummaryCacheStore(tmp_path)
    pipe = SummaryPipeline(require_source=False, retrieval=ret, generator=gen, cache=cache, topic_top_k=1)

    pipe.generate_or_get("P")
    # 写入一个不兼容版本的缓存
    cache.write("P", _sample_result("P"))
    entry = cache.read("P")
    cache.write("P", entry.summary)
    # 手动改版本号模拟不兼容
    p = cache.path("P")
    import json

    data = json.loads(p.read_text())
    data["schema_version"] = 999
    p.write_text(json.dumps(data, ensure_ascii=False))

    _, _, _, from_cache = pipe.generate_or_get("P")
    assert from_cache is False  # schema 不兼容 → 重新生成
    assert gen.calls == 2


def test_cache_delete(tmp_path):
    from app.services.summary_pipeline import SummaryCacheStore

    cache = SummaryCacheStore(tmp_path)
    cache.write("P", _sample_result("P"))
    assert cache.read("P") is not None
    assert cache.delete("P") is True
    assert cache.read("P") is None


# ---------------- API ----------------


class _FakeSummaryPipeline:
    """有 generate_or_get 方法的假 pipeline，供 API 测试。"""

    def __init__(self, result=None, error=False):
        self._result = result
        self._error = error

    def generate_or_get(self, policy_id):
        if self._error:
            raise SummaryGenerationError("boom")
        return (
            self._result or _sample_result(policy_id),
            "2026-01-01T00:00:00+00:00",
            SUMMARY_SCHEMA_VERSION,
            False,
        )


def _override(app, *, pipeline=None, storage_exists=None):
    from app.api.policies import get_summary_pipeline, get_storage

    if pipeline is not None:
        app.dependency_overrides[get_summary_pipeline] = lambda: pipeline
    if storage_exists is not None:

        class _FS:
            def exists(self, policy_id):
                return storage_exists

            def policy_dir(self, policy_id):
                from pathlib import Path
                return Path(__file__).parent / '_no_pdf_fixture' / policy_id

        app.dependency_overrides[get_storage] = lambda: _FS()

    def _clear():
        app.dependency_overrides.pop(get_summary_pipeline, None)
        app.dependency_overrides.pop(get_storage, None)

    return _clear


def test_api_summary_success():
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeSummaryPipeline(), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.get(f"/api/v1/policies/{uuid.uuid4()}/summary")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["basic_info"]["product_name"]["status"] == "found"
    finally:
        clear()


def test_api_summary_nonexistent_404():
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeSummaryPipeline(), storage_exists=False)
    try:
        c = TestClient(app)
        r = c.get(f"/api/v1/policies/{uuid.uuid4()}/summary")
        assert r.status_code == 404
    finally:
        clear()


def test_api_summary_not_ready_409(monkeypatch):
    import uuid

    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "require_ready_for_ask", True)
    clear = _override(app, pipeline=_FakeSummaryPipeline(), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.get(f"/api/v1/policies/{uuid.uuid4()}/summary")
        assert r.status_code == 409
    finally:
        clear()


def test_api_summary_generator_error_502():
    import uuid

    from fastapi.testclient import TestClient

    from app.main import app

    clear = _override(app, pipeline=_FakeSummaryPipeline(error=True), storage_exists=True)
    try:
        c = TestClient(app)
        r = c.get(f"/api/v1/policies/{uuid.uuid4()}/summary")
        assert r.status_code == 502
    finally:
        clear()
