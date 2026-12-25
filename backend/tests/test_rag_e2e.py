"""Phase 8C — End-to-End RAG 集成测试（fake，无网络、无模型）。

验证完整链路：Frontend query
→ RetrievalPipeline（FakeRetriever + FakeReranker）
→ EvidenceBuilder
→ FakeAnswerGenerator
→ PolicyAskResponse

要点（spec item 10）：
- 前端只发 query；不提供 chunks / evidence / scores / model / prompt
- 空证据时跳过 LLM（llm_call_count == 0），返回 insufficient_evidence=true
- 引用溯源（chunk_id / 页码）完全由后端从 EvidencePack 映射
"""

from __future__ import annotations

from app.evidence.builder import build_evidence_pack
from app.llm.fake import FakeAnswerGenerator
from app.reranking.base import Reranker
from app.schemas.evidence import GroundedAnswer
from app.schemas.retrieval import RerankedResult
from app.services.retrieval_pipeline import RetrievalPipeline
from app.services.rag_pipeline import RAGPipeline


def _make(chunk_id: str, rerank_rank: int, text: str, page=6) -> RerankedResult:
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


def _candidates(policy_id: str = "pingan_1810") -> list[RerankedResult]:
    return [
        _make(f"{policy_id}-c00008", 1, "宽限期内我们仍承担保险责任。", page=6),
        _make(f"{policy_id}-c00009", 2, "合同效力恢复需补交保费。", page=6),
        _make(f"{policy_id}-c00012", 3, "甲状腺癌属于重大疾病。", page=8),
    ]


class _FakeRetriever:
    """HybridRetriever 的桩：直接返回预置候选（不接 Milvus）。"""

    def __init__(self, candidates):
        self._candidates = candidates

    def retrieve(self, policy_id, query, top_k=None, mode="hybrid"):
        return self._candidates[: top_k] if top_k else self._candidates


class _FakeReranker(Reranker):
    """Reranker 的桩：保持顺序，仅重排名次（不加载模型）。"""

    @property
    def name(self) -> str:
        return "fake"

    def rerank(self, query, candidates, top_k=None):
        out = []
        for i, c in enumerate(candidates, start=1):
            out.append(
                RerankedResult(
                    chunk_id=c.chunk_id,
                    policy_id=c.policy_id,
                    text=c.text,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    source_file=c.source_file,
                    retrieval_score=c.retrieval_score,
                    retrieval_rank=c.retrieval_rank,
                    reranker_score=c.reranker_score,
                    rerank_rank=i,
                )
            )
        return out[:top_k] if top_k else out


def _build_rag(policy_id: str = "pingan_1810"):
    retrieval = RetrievalPipeline(
        retriever=_FakeRetriever(_candidates(policy_id)),
        reranker=_FakeReranker(),
    )
    return RAGPipeline(retrieval=retrieval, generator=FakeAnswerGenerator())


def test_e2e_fake_pipeline_returns_grounded_with_mapped_citations():
    rag = _build_rag()
    out = rag.ask("pingan_1810", "忘记交保费会怎样？")
    assert isinstance(out, GroundedAnswer)
    assert out.insufficient_evidence is False
    assert rag.last_pack.evidence_count == 3
    assert out.citations[0].evidence_id == "E1"
    # 引用溯源必须来自 EvidencePack，而非前端 / 模型
    assert out.citations[0].chunk_id == "pingan_1810-c00008"
    assert out.citations[0].page_start == 6
    assert rag.llm_call_count == 0


def test_e2e_empty_evidence_skips_llm_via_full_chain():
    # 候选为空 → EvidencePack 为空 → 不调用 LLM
    retrieval = RetrievalPipeline(
        retriever=_FakeRetriever([]), reranker=_FakeReranker()
    )
    rag = RAGPipeline(retrieval=retrieval, generator=FakeAnswerGenerator())
    out = rag.ask("pingan_1810", "x")
    assert out.insufficient_evidence is True
    assert out.citations == []
    assert rag.last_pack is not None
    assert rag.last_pack.evidence_count == 0
    assert rag.llm_call_count == 0  # LLM 从未被调用


def test_e2e_wrong_policy_fail_fast_in_builder():
    # RetrievalPipeline 桩混入其它保单结果 → EvidenceBuilder 应 fail fast
    mixed = _candidates("pingan_1810") + [
        _make("otherpolicy-c00001", 4, "其它保单条款", page=3)
    ]
    retrieval = RetrievalPipeline(
        retriever=_FakeRetriever(mixed), reranker=_FakeReranker()
    )
    rag = RAGPipeline(retrieval=retrieval, generator=FakeAnswerGenerator())
    import pytest

    with pytest.raises(ValueError):
        rag.ask("pingan_1810", "x")


def test_e2e_pack_is_deterministic():
    a = build_evidence_pack("pingan_1810", "q", _candidates())
    b = build_evidence_pack("pingan_1810", "q", _candidates())
    assert [ev.evidence_id for ev in a.evidences] == [ev.evidence_id for ev in b.evidences]
    assert [ev.chunk_id for ev in a.evidences] == [ev.chunk_id for ev in b.evidences]
