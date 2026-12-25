"""Reranker provider 抽象 + 工厂 + pipeline 可替换性测试（默认 pytest，不加载真实模型）。

覆盖 spec item 13 / 14：
    - FakeReranker：deterministic、no network、no model、保留 metadata、正确重排、
      empty 支持、top_k>candidates 支持、input 不被 mutation、rank 重新编号、score finite
    - Reranker factory：local_bge 正确构建；未知 provider fail fast
    - Cloud swap 架构测试：FakeCloudReranker 实现同一 Reranker 接口，pipeline 无需改动即可工作
"""

from __future__ import annotations

import uuid
from typing import List, Optional

import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_reranker_pipeline, get_retriever
from app.config import settings
from app.main import app as _app
from app.reranking import Reranker, build_reranker, RerankerProviderError
from app.reranking.local_bge import LocalBGEReranker
from app.schemas.retrieval import RerankedResult, RetrievalResult
from app.services.retrieval_pipeline import RetrievalPipeline


# ---------- fakes ----------

class _FakeHybridRetriever:
    """测试用候选检索器：返回确定性候选（不接 Milvus）。"""

    def __init__(self, docs: List[tuple]) -> None:
        self._docs = docs

    def retrieve(
        self, policy_id: str, query: str, top_k: Optional[int] = None, mode: str = "hybrid"
    ) -> List[RetrievalResult]:
        top_k = top_k or settings.reranker_candidate_k
        out: List[RetrievalResult] = []
        for i, (cid, text) in enumerate(self._docs[:top_k], start=1):
            out.append(
                RetrievalResult(
                    chunk_id=cid,
                    policy_id=policy_id,
                    text=text,
                    page_start=1,
                    page_end=2,
                    score=1.0 - i * 0.01,
                    rank=i,
                    source_file="o.pdf",
                )
            )
        return out


class FakeReranker(Reranker):
    """确定性 fake reranker：按 query 与 chunk 文本的字符重叠度打分（越高越相关）。

    weight 用于区分 local / cloud 两种“实现风格”，但都实现同一 Reranker 接口。
    """

    def __init__(self, weight: str = "overlap") -> None:
        self._weight = weight

    @property
    def name(self) -> str:
        return f"fake:{self._weight}"

    def rerank(
        self, query: str, candidates: List[RetrievalResult], top_k: Optional[int] = None
    ) -> List[RerankedResult]:
        if not candidates:
            return []
        top_k = top_k or settings.reranker_final_k
        scored = []
        for c in candidates:
            if self._weight == "overlap":
                score = float(sum(1 for ch in set(query) if ch in c.text))
            else:  # jaccard
                q, t = set(query), set(c.text)
                score = len(q & t) / (len(q | t) or 1)
            scored.append((c, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        out: List[RerankedResult] = []
        for rank, (c, s) in enumerate(scored, start=1):
            out.append(
                RerankedResult(
                    chunk_id=c.chunk_id,
                    policy_id=c.policy_id,
                    text=c.text,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    source_file=c.source_file,
                    retrieval_score=c.score,
                    retrieval_rank=c.rank,
                    reranker_score=s,
                    rerank_rank=rank,
                )
            )
        return out[:top_k]


class FakeLocalReranker(FakeReranker):
    def __init__(self) -> None:
        super().__init__(weight="overlap")


class FakeCloudReranker(FakeReranker):
    """“云端”风格的 fake reranker：与 FakeLocalReranker 评分函数不同，但同接口。

    证明 provider abstraction 真的可替换——pipeline 无需改动即可接入。
    """

    def __init__(self) -> None:
        super().__init__(weight="jaccard")

    @property
    def name(self) -> str:
        return "fake-cloud"


# ---------- docs ----------

DOCS = [
    ("P-c00000", "身份证件与申请材料办理退保"),
    ("P-c00001", "犹豫期后退保仅退还现金价值，非所交保费全额"),
    ("P-c00002", "宽限期为六十日，宽限期内合同有效"),
    ("P-c00003", "等待期九十日内出险不给付"),
    ("P-c00004", "红利分配方式包含现金领取与累积生息"),
    ("P-c00005", "保单贷款最高不超过现金价值的百分之八十"),
    ("P-c00006", "身故保险金按基本保额给付"),
    ("P-c00007", "保费自动垫交以现金价值抵扣"),
    ("P-c00008", "复效申请需在两年内向公司提出"),
    ("P-c00009", "合同争议可提交仲裁或诉讼"),
]


# ---------- FakeReranker 行为测试 ----------

def test_fake_reranker_reorders_and_metadata_preserved():
    retriever = _FakeHybridRetriever(DOCS)
    reranker = FakeLocalReranker()
    pipeline = RetrievalPipeline(retriever, reranker, candidate_k=10, final_k=5)

    results = pipeline.retrieve_reranked("P", "退保 现金价值", top_k=5)

    assert len(results) == 5
    # rank 重新编号 1..5
    assert [r.rerank_rank for r in results] == [1, 2, 3, 4, 5]
    # 重排后：包含“退保/现金价值”的 chunk 应被提到最前
    assert results[0].chunk_id == "P-c00001"
    # 保留重排前信号
    for r in results:
        assert r.retrieval_rank >= 1
        assert isinstance(r.retrieval_score, float)
        assert isinstance(r.reranker_score, float)
        assert r.policy_id == "P"
        assert r.source_file == "o.pdf"


def test_fake_reranker_score_finite_and_descending():
    reranker = FakeLocalReranker()
    cands = [
        RetrievalResult(chunk_id=f"C{i}", policy_id="P", text=t, page_start=1,
                        page_end=2, score=1.0, rank=i + 1, source_file="o.pdf")
        for i, t in enumerate(["退保现金价值", "宽限期", "等待期", "保单贷款"])
    ]
    out = reranker.rerank("退保 现金价值", cands, top_k=4)
    scores = [r.reranker_score for r in out]
    assert all(__import__("math").isfinite(s) for s in scores)
    assert scores == sorted(scores, reverse=True)


def test_fake_reranker_empty_candidates():
    assert FakeLocalReranker().rerank("q", [], top_k=5) == []


def test_fake_reranker_topk_greater_than_candidates():
    reranker = FakeLocalReranker()
    cands = [
        RetrievalResult(chunk_id="C1", policy_id="P", text="退保现金价值full",
                        page_start=1, page_end=2, score=1.0, rank=1, source_file="o.pdf"),
        RetrievalResult(chunk_id="C2", policy_id="P", text="宽限期",
                        page_start=1, page_end=2, score=0.9, rank=2, source_file="o.pdf"),
    ]
    out = reranker.rerank("退保", cands, top_k=10)
    assert len(out) == 2
    assert [r.rerank_rank for r in out] == [1, 2]


def test_fake_reranker_does_not_mutate_input():
    reranker = FakeLocalReranker()
    cands = [
        RetrievalResult(chunk_id="C1", policy_id="P", text="退保现金价值",
                        page_start=1, page_end=2, score=1.0, rank=1, source_file="o.pdf"),
        RetrievalResult(chunk_id="C2", policy_id="P", text="宽限",
                        page_start=1, page_end=2, score=0.9, rank=2, source_file="o.pdf"),
    ]
    snapshot = [(c.chunk_id, c.rank, c.score) for c in cands]
    reranker.rerank("退保", cands, top_k=2)
    assert [(c.chunk_id, c.rank, c.score) for c in cands] == snapshot


# ---------- factory 测试 ----------

def test_factory_builds_local_bge_without_model_load():
    r = build_reranker("local_bge")
    assert isinstance(r, LocalBGEReranker)
    assert r.name.startswith("local_bge:")


def test_factory_unknown_provider_fails_fast():
    with pytest.raises(RerankerProviderError):
        build_reranker("does-not-exist")


def test_factory_cloud_provider_not_implemented_fails_fast():
    with pytest.raises(RerankerProviderError):
        build_reranker("cloud")


# ---------- cloud swap 架构测试（spec item 14）----------

@pytest.mark.parametrize("reranker", [FakeLocalReranker(), FakeCloudReranker()])
def test_pipeline_works_with_local_or_cloud_reranker(reranker):
    """同一 pipeline、不同 provider 实现，无需改动 pipeline 代码（spec item 14）。

    不同 provider 的评分函数不同、最终排序可能不同——本测试只证明 pipeline
    能无缝接入任一 Reranker 实现，输出合法 RerankedResult 且保留重排前信号。
    """
    # 候选的 (chunk_id -> 原 retrieval_rank) 映射，用于校验 retrieval_rank 被保留
    cand_rank = {cid: i + 1 for i, (cid, _) in enumerate(DOCS[:10])}

    retriever = _FakeHybridRetriever(DOCS)
    pipeline = RetrievalPipeline(retriever, reranker, candidate_k=10, final_k=5)
    out = pipeline.retrieve_reranked("P", "退保 现金价值", top_k=5)

    assert len(out) == 5
    assert all(isinstance(r, RerankedResult) for r in out)
    assert [r.rerank_rank for r in out] == [1, 2, 3, 4, 5]
    # 两位 provider 都把“提到退保/现金价值”的 chunk 提到首位（相关项被提前）
    assert out[0].chunk_id in {"P-c00000", "P-c00001", "P-c00007"}
    # 重排前信号在两种 provider 下都正确回填、且未被破坏
    for r in out:
        assert r.retrieval_rank == cand_rank[r.chunk_id]
        assert isinstance(r.retrieval_score, float)
        assert isinstance(r.reranker_score, float)


def test_local_reranker_pulls_cash_value_chunk_to_top():
    """LocalReranker（字符重叠）应把「退保+现金价值」正文提到首位。"""
    retriever = _FakeHybridRetriever(DOCS)
    pipeline = RetrievalPipeline(retriever, FakeLocalReranker(), candidate_k=10, final_k=5)
    out = pipeline.retrieve_reranked("P", "退保 现金价值", top_k=5)
    assert out[0].chunk_id == "P-c00001"
    assert out[0].retrieval_rank == 2


def test_pipeline_retrieve_non_rerank_passthrough():
    """非重排模式走 retriever，返回 RetrievalResult。"""
    retriever = _FakeHybridRetriever(DOCS)
    reranker = FakeLocalReranker()
    pipeline = RetrievalPipeline(retriever, reranker)
    out = pipeline.retrieve("P", "退保", mode="hybrid", top_k=3)
    assert all(isinstance(r, RetrievalResult) for r in out)
    assert len(out) == 3


# ---------- API 集成测试：hybrid_rerank 端点 ----------

def test_search_endpoint_hybrid_rerank_returns_reranked():
    """POST /search mode=hybrid_rerank 应返回 PolicyRerankResponse（含 reranker 信号）。"""
    policy_id = str(uuid.uuid4())
    retriever = _FakeHybridRetriever(DOCS)
    pipeline = RetrievalPipeline(retriever, FakeLocalReranker(), candidate_k=10, final_k=5)

    def _pipeline():
        return pipeline

    def _retriever():
        # 仅用于避免 endpoint 默认构造真实 Milvus；hybrid_rerank 分支不会真正调用它
        return retriever

    _app.dependency_overrides[get_reranker_pipeline] = _pipeline
    _app.dependency_overrides[get_retriever] = _retriever
    try:
        with TestClient(_app) as client:
            resp = client.post(
                f"/api/v1/policies/{policy_id}/search",
                json={"query": "退保 现金价值", "mode": "hybrid_rerank", "top_k": 3},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["top_k"] == 3
            assert body["candidate_k"] == 10
            assert "reranker" in body and body["reranker"].startswith("fake")
            assert len(body["results"]) == 3
            r0 = body["results"][0]
            assert r0["rerank_rank"] == 1
            assert "reranker_score" in r0 and "retrieval_rank" in r0
            assert r0["chunk_id"] == "P-c00001"
    finally:
        _app.dependency_overrides.clear()


def test_search_endpoint_legacy_mode_still_works():
    """回归：默认 dense 模式（不重排）端点行为不变。"""
    policy_id = str(uuid.uuid4())
    retriever = _FakeHybridRetriever(DOCS)

    def _retriever():
        return retriever

    _app.dependency_overrides[get_retriever] = _retriever
    try:
        with TestClient(_app) as client:
            resp = client.post(
                f"/api/v1/policies/{policy_id}/search",
                json={"query": "退保", "top_k": 2},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert len(body["results"]) == 2
            # 非重排模式：不含 reranker 信号
            assert "reranker_score" not in body["results"][0]
            assert "score" in body["results"][0] and "rank" in body["results"][0]
    finally:
        _app.dependency_overrides.clear()


# ---------- 真实 BGE reranker smoke（spec item 15，门控 KDBD_RERANKER_SMOKE=1）----------

@pytest.mark.reranker_smoke
def test_real_bge_reranker_scores_relevant_higher():
    """真实加载 BAAI/bge-reranker-v2-m3，验证其把「退保/现金价值」相关候选排到更前。

    不写死绝对阈值，只断言：对 query「退保是不是把以前交的钱全退给我？」，
    Candidate B（退保只退现金价值）的 reranker 分数高于 Candidate A（身份证件办理）。
    """
    import os

    if os.environ.get("KDBD_RERANKER_SMOKE") != "1":
        pytest.skip("需要 KDBD_RERANKER_SMOKE=1 与可下载的 BAAI/bge-reranker-v2-m3")

    from app.reranking.local_bge import LocalBGEReranker

    reranker = LocalBGEReranker()

    query = "退保是不是把以前交的钱全退给我？"
    cand_a = RetrievalResult(
        chunk_id="A", policy_id="P",
        text="办理退保需提供投保人身份证件、保险合同及退保申请书等材料。",
        page_start=1, page_end=2, score=0.5, rank=1, source_file="o.pdf",
    )
    cand_b = RetrievalResult(
        chunk_id="B", policy_id="P",
        text="犹豫期后退保，保险公司只退还保单的现金价值，并非所交保费全额。",
        page_start=3, page_end=4, score=0.5, rank=2, source_file="o.pdf",
    )

    out = reranker.rerank(query, [cand_a, cand_b], top_k=2)
    assert len(out) == 2
    score_a = next(r.reranker_score for r in out if r.chunk_id == "A")
    score_b = next(r.reranker_score for r in out if r.chunk_id == "B")

    assert score_b > score_a, f"期望 B(现金价值) > A(身份证件): B={score_b} A={score_a}"
    # 且 B 应被重排到首位
    assert out[0].chunk_id == "B"
    # 保留重排前信号
    assert out[0].retrieval_rank == 2
