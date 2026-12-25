"""检索编排（Retriever）。

职责：
    query text
        → embedding_engine.embed_query
        → milvus_store.search（恒带 policy_id 过滤）
        → 包装成 list[RetrievalResult]，按 rank=1..K 排序返回

不负责：生成 embedding、向量库连接细节、评测。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from app.config import settings
from app.embeddings.embedding_engine import EmbeddingEngine
from app.embeddings.hybrid_embedding_engine import (
    HybridEmbeddingEngine,
)
from app.schemas.retrieval import RetrievalResult
from app.vector_store.milvus_store import HybridMilvusStore, MilvusStore

RetrievalMode = Literal["dense", "sparse", "hybrid"]


class Retriever:
    """查询 → 向量 → Milvus 检索 → 排序结果。"""

    def __init__(
        self,
        embedding_engine: EmbeddingEngine,
        milvus_store: MilvusStore,
        default_top_k: int | None = None,
    ) -> None:
        self.embedding_engine = embedding_engine
        self.milvus_store = milvus_store
        self.default_top_k = default_top_k or settings.retrieval_default_top_k

    def retrieve(
        self,
        policy_id: str,
        query: str,
        top_k: int | None = None,
        mode: RetrievalMode = "dense",
    ) -> List[RetrievalResult]:
        """Phase 6 dense-only 检索。

        `mode` 参数保留是为了让 API 层以统一签名调用（HybridRetriever 也接受 mode）；
        Phase 6 引擎只产出 dense 向量，mode 在此被忽略（恒为 dense 语义）。
        """
        top_k = top_k or self.default_top_k
        vec = self.embedding_engine.embed_query(query)
        hits = self.milvus_store.search(policy_id, vec, top_k=top_k)

        results: List[RetrievalResult] = []
        for rank, h in enumerate(hits, start=1):
            results.append(
                RetrievalResult(
                    chunk_id=h["chunk_id"],
                    policy_id=h.get("policy_id") or policy_id,
                    text=h.get("text", ""),
                    page_start=h.get("page_start", 0),
                    page_end=h.get("page_end", 0),
                    score=h.get("score", 0.0),
                    rank=rank,
                    source_file=h.get("source_file", ""),
                )
            )
        return results


class HybridRetriever:
    """Phase 7A 检索编排：BGE-M3 hybrid → {dense, sparse, hybrid} → Milvus → 排序。

    关键约束（来自 spec）：
        - query 只经一次 embed_query（BGE-M3 同时产出 dense+sparse），
          三类模式不允许使用「不同的 query preprocessing」——它们共享同一份向量。
        - 路由由 `mode` 决定：
            dense   → HybridMilvusStore.dense_search(COSINE)
            sparse  → HybridMilvusStore.sparse_search(IP)
            hybrid  → HybridMilvusStore.hybrid_search(RRF 融合)
    """

    def __init__(
        self,
        embedding_engine: HybridEmbeddingEngine,
        milvus_store: HybridMilvusStore,
        default_top_k: int | None = None,
    ) -> None:
        self.embedding_engine = embedding_engine
        self.milvus_store = milvus_store
        self.default_top_k = default_top_k or settings.retrieval_default_top_k

    def retrieve(
        self,
        policy_id: str,
        query: str,
        top_k: int | None = None,
        mode: RetrievalMode = "dense",
    ) -> List[RetrievalResult]:
        top_k = top_k or self.default_top_k
        # 单一 embed 入口：dense 与 sparse 由同一个 BGE-M3 调用产生，无差异预处理。
        emb = self.embedding_engine.embed_query(query)

        if mode == "dense":
            hits = self.milvus_store.dense_search(
                policy_id, emb.dense.tolist(), top_k=top_k
            )
        elif mode == "sparse":
            hits = self.milvus_store.sparse_search(policy_id, emb.sparse, top_k=top_k)
        elif mode == "hybrid":
            hits = self.milvus_store.hybrid_search(
                policy_id, emb.dense.tolist(), emb.sparse, top_k=top_k
            )
        else:
            raise ValueError(f"不支持的检索模式：{mode!r}（应为 dense/sparse/hybrid）")

        results: List[RetrievalResult] = []
        for rank, h in enumerate(hits, start=1):
            results.append(
                RetrievalResult(
                    chunk_id=h["chunk_id"],
                    policy_id=h.get("policy_id") or policy_id,
                    text=h.get("text", ""),
                    page_start=h.get("page_start", 0),
                    page_end=h.get("page_end", 0),
                    score=h.get("score", 0.0),
                    rank=rank,
                    source_file=h.get("source_file", ""),
                )
            )
        return results
