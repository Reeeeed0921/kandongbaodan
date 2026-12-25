"""Phase 8B/8C — Answer Generator / RAGPipeline / /ask 接口测试。

安全约束验证（来自 spec）：
- 默认 pytest 绝对不要求 DEEPSEEK_API_KEY（使用 FakeAnswerGenerator）。
- 仅 KDBD_DEEPSEEK_SMOKE=1 时才允许真实 DeepSeek 调用；
  且真实调用前若 DEEPSEEK_API_KEY 缺失则 skip / fail-fast，绝不硬编码 key。

覆盖：
A. FakeAnswerGenerator 对非空包返回带引用回答（含 chunk_id）
B. FakeAnswerGenerator 对空包标记 insufficient_evidence（且 llm_call_count=0）
C. DeepSeekAnswerGenerator 无 Key 时 fail-fast（RuntimeError），不打印 key
D. factory：fake 可构建、未知 provider 报错、deepseek 无 key 报错
E. RAGPipeline 编排（fake retrieval + fake generator）产出 GroundedAnswer + pack
F. /ask 端点（override 依赖为 fake）返回 PolicyAskResponse 且含 citations（chunk_id）
G. [smoke] 真实 DeepSeek 结构化输出（需 KDBD_DEEPSEEK_SMOKE=1 + DEEPSEEK_API_KEY）
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from app.evidence.builder import build_evidence_pack
from app.llm.base import AnswerGenerator, RAGGenerationError
from app.llm.fake import FakeAnswerGenerator
from app.llm.factory import AnswerGeneratorProviderError, build_answer_generator
from app.schemas.evidence import AnswerCitation, EvidencePack, GroundedAnswer
from app.schemas.retrieval import RerankedResult


def _make_reranked(chunk_id: str, rerank_rank: int, text: str, page=6) -> RerankedResult:
    return RerankedResult(
        chunk_id=chunk_id,
        policy_id=chunk_id.rsplit("-c", 1)[0],
        text=text,
        page_start=page,
        page_end=page,
        source_file="pingan_1810.pdf",
        retrieval_score=0.9,
        retrieval_rank=rerank_rank,
        reranker_score=1.0,
        rerank_rank=rerank_rank,
    )


def _sample_results(policy_id: str = "pingan_1810") -> list[RerankedResult]:
    return [
        _make_reranked(f"{policy_id}-c00008", 1, "宽限期内我们仍承担保险责任。", page=6),
        _make_reranked(f"{policy_id}-c00009", 2, "合同效力恢复需补交保费。", page=6),
        _make_reranked(f"{policy_id}-c00012", 3, "甲状腺癌属于重大疾病。", page=8),
    ]


# A. Fake 对非空包
def test_fake_generator_returns_grounded_answer_with_citations():
    gen = FakeAnswerGenerator()
    pack = build_evidence_pack("pingan_1810", "忘记交保费会怎样？", _sample_results())
    out = gen.generate("忘记交保费会怎样？", pack)

    assert isinstance(out, GroundedAnswer)
    assert out.insufficient_evidence is False
    assert len(out.citations) == pack.evidence_count == 3
    assert all(isinstance(c, AnswerCitation) for c in out.citations)
    assert out.citations[0].evidence_id == "E1"
    assert out.citations[0].page_start == 6
    assert out.citations[0].chunk_id == "pingan_1810-c00008"


# B. Fake 对空包：无 LLM 调用
def test_fake_generator_insufficient_when_empty_and_no_llm_call():
    gen = FakeAnswerGenerator()
    empty = EvidencePack(policy_id="pingan_1810", query="q", evidence_count=0)
    out = gen.generate("q", empty)
    assert out.insufficient_evidence is True
    assert out.citations == []
    assert gen.llm_call_count == 0


# C. DeepSeek 无 Key fail-fast（不依赖 openai 是否安装，先查 key）
def test_deepseek_provider_fails_fast_without_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from app.llm.deepseek_provider import DeepSeekAnswerGenerator

    with pytest.raises(RuntimeError) as exc:
        DeepSeekAnswerGenerator()
    assert "DEEPSEEK_API_KEY is not configured" in str(exc.value)


# D. factory
def test_factory_builds_fake_and_rejects_unknown():
    assert isinstance(build_answer_generator("fake"), FakeAnswerGenerator)
    with pytest.raises(AnswerGeneratorProviderError):
        build_answer_generator("does-not-exist")


def test_factory_deepseek_without_key_fails(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        build_answer_generator("deepseek")


# E. RAGPipeline 编排（fake retrieval + fake generator）
class _FakeRetrieval:
    def __init__(self, results):
        self._results = results

    def retrieve_reranked(self, policy_id, query, mode="hybrid", top_k=None):
        return self._results


def test_rag_pipeline_orchestrates_pack_and_generator():
    from app.services.rag_pipeline import RAGPipeline

    rag = RAGPipeline(
        retrieval=_FakeRetrieval(_sample_results()),
        generator=FakeAnswerGenerator(),
    )
    grounded = rag.ask("pingan_1810", "忘记交保费会怎样？")
    assert isinstance(grounded, GroundedAnswer)
    assert grounded.insufficient_evidence is False
    assert rag.last_pack is not None
    assert rag.last_pack.evidence_count == 3
    assert rag.generator_name == "fake"
    assert rag.llm_call_count == 0  # fake 桩不调用外部


# F. /ask 端点集成（override 依赖为 fake，自包含 TestClient）
def test_ask_endpoint_only_needs_query_returns_citations(_legacy_api_test_identity):
    from app.api import policies as policies_module
    from app.main import app as fastapi_app
    from app.services.rag_pipeline import RAGPipeline
    from fastapi.testclient import TestClient

    pid = "11111111-1111-1111-1111-111111111111"
    auth_store, user = _legacy_api_test_identity
    auth_store.bind_policy(pid, user.id)
    rag = RAGPipeline(
        retrieval=_FakeRetrieval(_sample_results(pid)),
        generator=FakeAnswerGenerator(),
    )

    class _FakeStorage:
        def exists(self, policy_id):
            return True

        def policy_dir(self, policy_id):
            from pathlib import Path
            return Path(__file__).parent / '_no_pdf_fixture' / policy_id

    fastapi_app.dependency_overrides[policies_module.get_rag_pipeline] = lambda: rag
    fastapi_app.dependency_overrides[policies_module.get_storage] = lambda: _FakeStorage()
    try:
        with TestClient(fastapi_app) as c:
            resp = c.post(
                f"/api/v1/policies/{pid}/ask",
                json={"query": "忘记交保费会怎样？"},
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["insufficient_evidence"] is False
        assert len(body["citations"]) == 3
        assert body["citations"][0]["evidence_id"] == "E1"
        # 引用溯源完全由后端从 EvidencePack 映射
        assert body["citations"][0]["chunk_id"] == f"{pid}-c00008"
        assert body["citations"][0]["page_start"] == 6
        assert "answer" in body and body["answer"]
    finally:
        fastapi_app.dependency_overrides.clear()


# G. 结构化输出校验 / 重试 / citation 映射（不联网，monkeypatch API 调用）
def _make_gen(max_retries: int = 1):
    from app.llm.deepseek_provider import DeepSeekAnswerGenerator

    gen = DeepSeekAnswerGenerator.__new__(DeepSeekAnswerGenerator)
    gen._model = "deepseek-chat"
    gen._max_retries = max_retries
    gen.llm_call_count = 0
    gen.last_prompt_tokens = 0
    gen.last_completion_tokens = 0
    gen.last_latency_s = 0.0
    return gen


def test_deepseek_structured_valid_json_maps_citations():
    gen = _make_gen()
    pack = build_evidence_pack("pingan_1810", "q", _sample_results())

    def _fake_call(query, context):
        gen.llm_call_count += 1
        return (
            '{"answer":"见证据 E1 与 E3。","citation_ids":["E1","E3"],'
            '"insufficient_evidence":false}'
        )

    gen._call_api = _fake_call
    out = gen.generate("q", pack)
    assert out.insufficient_evidence is False
    assert [c.evidence_id for c in out.citations] == ["E1", "E3"]
    # 页码 / chunk_id 由后端从 EvidencePack 映射，而非来自模型
    assert out.citations[0].chunk_id == "pingan_1810-c00008"
    assert out.citations[1].chunk_id == "pingan_1810-c00012"
    assert gen.llm_call_count == 1


def test_deepseek_flash_json_request_disables_thinking(monkeypatch):
    import app.llm.deepseek_provider as module

    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))],
        )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(module, "OpenAI", lambda **_kwargs: fake_client)
    gen = module.DeepSeekAnswerGenerator(model="deepseek-flash", api_key="fake-test-key")

    assert gen._call_api("测试问题", "测试证据") == "{}"
    assert captured["model"] == "deepseek-flash"
    assert captured["response_format"] == {"type": "json_object"}
    assert captured["extra_body"] == {"thinking": {"type": "disabled"}}


def test_deepseek_structured_invalid_then_valid_retries():
    gen = _make_gen(max_retries=1)
    calls = {"n": 0}

    def _fake_call(query, context):
        calls["n"] += 1
        gen.llm_call_count += 1
        if calls["n"] == 1:
            return "not valid json {{{"  # 第一次无效
        return '{"answer":"ok","citation_ids":["E2"],"insufficient_evidence":false}'

    gen._call_api = _fake_call
    pack = build_evidence_pack("pingan_1810", "q", _sample_results())
    out = gen.generate("q", pack)
    assert out.insufficient_evidence is False
    assert out.citations[0].evidence_id == "E2"
    assert gen.llm_call_count == 2  # 重试了一次


def test_deepseek_structured_invalid_after_retries_raises():
    from app.llm.deepseek_provider import RAGGenerationError

    gen = _make_gen(max_retries=1)
    calls = {"n": 0}

    def _fake_call(query, context):
        calls["n"] += 1
        gen.llm_call_count += 1
        return "always invalid json"

    gen._call_api = _fake_call
    pack = build_evidence_pack("pingan_1810", "q", _sample_results())
    with pytest.raises(RAGGenerationError):
        gen.generate("q", pack)
    # 初始 + 1 次重试
    assert gen.llm_call_count == 2


def test_deepseek_structured_e99_rejected():
    gen = _make_gen(max_retries=0)  # 不重试，直接失败
    calls = {"n": 0}

    def _fake_call(query, context):
        calls["n"] += 1
        gen.llm_call_count += 1
        return '{"answer":"x","citation_ids":["E99"],"insufficient_evidence":false}'

    gen._call_api = _fake_call
    pack = build_evidence_pack("pingan_1810", "q", _sample_results())
    from app.llm.deepseek_provider import RAGGenerationError

    with pytest.raises(RAGGenerationError):
        gen.generate("q", pack)
    assert gen.llm_call_count == 1


# H. 真实 DeepSeek smoke（门控）
@pytest.mark.deepseek_smoke
def test_real_deepseek_structured_output():
    if os.environ.get("KDBD_DEEPSEEK_SMOKE") != "1":
        pytest.skip("set KDBD_DEEPSEEK_SMOKE=1 to run real DeepSeek smoke")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        pytest.skip("DEEPSEEK_API_KEY not configured in environment")

    gen = build_answer_generator("deepseek")
    assert isinstance(gen, AnswerGenerator)

    pack = build_evidence_pack("pingan_1810", "忘记交保费会怎样？", _sample_results())
    out = gen.generate("忘记交保费会怎样？", pack)
    assert isinstance(out, GroundedAnswer)
    assert out.answer.strip() != ""
    # 结构化输出：citation_ids 必须 ∈ EvidencePack
    valid_ids = {ev.evidence_id for ev in pack.evidences}
    for c in out.citations:
        assert c.evidence_id in valid_ids
        assert c.chunk_id in {ev.chunk_id for ev in pack.evidences}
