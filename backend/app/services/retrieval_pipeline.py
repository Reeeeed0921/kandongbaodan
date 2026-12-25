"""检索 pipeline（编排层）。

    Query
        → HybridRetriever.retrieve(mode="hybrid", top_k=candidate_k)   # TopN 候选
        → Reranker.rerank(query, candidates, top_k=final_k)            # Final TopK

API 只调用本 service，不直接操作 Milvus / Reranker / 模型。
Reranker provider 由 config.reranker_provider 决定（当前 local_bge；未来 cloud），
pipeline 本身不感知具体实现。
"""

from __future__ import annotations

from typing import List, Optional

from app.config import settings
from app.embeddings.hybrid_embedding_engine import (
    HybridEmbeddingEngine,
    build_hybrid_embedding_engine,
)
from app.retrieval.retriever import HybridRetriever
from app.reranking.base import Reranker
from app.reranking.factory import build_reranker
from app.schemas.retrieval import RerankedResult, RetrievalResult
from app.vector_store.milvus_store import HybridMilvusStore


class RetrievalPipeline:
    """端到端检索编排：候选检索（HybridRetriever）+ 可选 Cross-Encoder 重排。"""

    def __init__(
        self,
        retriever: HybridRetriever,
        reranker: Optional[Reranker] = None,
        candidate_k: Optional[int] = None,
        final_k: Optional[int] = None,
    ) -> None:
        self.retriever = retriever
        self.reranker = reranker
        self.candidate_k = candidate_k or settings.reranker_candidate_k
        self.final_k = final_k or settings.reranker_final_k

    def retrieve(
        self,
        policy_id: str,
        query: str,
        mode: str = "dense",
        top_k: Optional[int] = None,
    ) -> List[RetrievalResult]:
        """纯向量检索（dense / sparse / hybrid），不重排。

        与 HybridRetriever.retrieve 行为一致，作为 pipeline 对非重排模式的统一入口。
        """
        return self.retriever.retrieve(
            policy_id, query, top_k=top_k or settings.retrieval_default_top_k, mode=mode
        )

    def retrieve_reranked(
        self,
        policy_id: str,
        query: str,
        mode: str = "hybrid",
        top_k: Optional[int] = None,
    ) -> List[RerankedResult]:
        """Hybrid TopN 候选 → Reranker → Final TopK。

        流程：先取 candidate_k 条候选（默认 10），再交给 Reranker 选 final_k 条（默认 5）。
        Cross-Encoder 无法救回未进入候选集的正确 chunk——候选上限由 candidate_k 决定。
        """
        if self.reranker is None:
            raise RuntimeError("retrieve_reranked 需要注入 Reranker（build_reranker()）")
        candidates = self.retriever.retrieve(
            policy_id, query, top_k=self.candidate_k, mode=mode
        )
        return self.reranker.rerank(query, candidates, top_k=top_k or self.final_k)


def build_retrieval_pipeline(
    reranker: Optional[Reranker] = None,
    embedding_engine: Optional[HybridEmbeddingEngine] = None,
    milvus_store: Optional[HybridMilvusStore] = None,
) -> RetrievalPipeline:
    """默认构建：HybridRetriever + 由 config provider 决定的 Reranker。

    测试可注入 fake retriever / fake reranker 以完全脱离真实模型与 Milvus。
    默认情况下本地 BGE Reranker 仅惰性加载（构造不触发模型下载/初始化）。
    """
    if embedding_engine is None:
        embedding_engine = build_hybrid_embedding_engine()
    if milvus_store is None:
        milvus_store = HybridMilvusStore()
    retriever = HybridRetriever(embedding_engine, milvus_store)
    if reranker is None:
        reranker = build_reranker()
    return RetrievalPipeline(retriever, reranker)
