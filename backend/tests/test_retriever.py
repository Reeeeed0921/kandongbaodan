"""Retriever 编排测试：query → embed → Milvus search → 排序结果。

使用 FakeEmbeddingEngine + 临时 Milvus，默认 pytest 即可运行，不加载真实模型。
FakeEmbeddingEngine 保证 query(text) == embed_documents([text])[0]，便于验证召回与排序。
"""

from __future__ import annotations

from app.chunking.chunker import chunk_document
from app.embeddings.embedding_engine import FakeEmbeddingEngine
from app.retrieval.retriever import Retriever
from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.services.document_indexer import DocumentIndexerService
from app.vector_store.milvus_store import MilvusStore


def _chunked(policy_id, texts):
    chunks = [
        DocumentChunk(
            chunk_id=f"{policy_id}-c{i:05d}",
            text=t,
            character_count=len(t),
            page_start=(i % 5) + 1,
            page_end=(i % 5) + 2,
        )
        for i, t in enumerate(texts)
    ]
    return ChunkedDocument(
        policy_id=policy_id,
        source_file="o.pdf",
        chunk_count=len(chunks),
        chunk_size=800,
        chunk_overlap=120,
        chunks=chunks,
    )


def _build(tmp_path, policy_id, texts, store=None):
    fake = FakeEmbeddingEngine()
    store = store or MilvusStore(
        uri=str(tmp_path / f"{policy_id}.db"),
        dimension=1024,
        metric_type="COSINE",
        collection_name="pc",
    )
    indexer = DocumentIndexerService(
        embedding_engine=fake, milvus_store=store, parsed_dir=tmp_path
    )
    indexer.index_policy(policy_id, _chunked(policy_id, texts))
    return fake, store


def test_retrieve_returns_ranked_results(tmp_path) -> None:
    texts = ["宽限期是60日", "等待期是90日", "现金价值定义"]
    fake, store = _build(tmp_path, "P", texts)
    retriever = Retriever(embedding_engine=fake, milvus_store=store)

    results = retriever.retrieve("P", "宽限期是60日", top_k=3)
    assert len(results) == 3
    # rank 从 1 开始递增
    assert [r.rank for r in results] == [1, 2, 3]
    # 最相似（与查询文本完全相同的 chunk）排第一
    assert results[0].chunk_id == "P-c00000"
    assert results[0].policy_id == "P"
    # 元数据完整
    assert results[0].text == "宽限期是60日"
    assert isinstance(results[0].page_start, int)
    assert isinstance(results[0].score, float)


def test_top_k_respected(tmp_path) -> None:
    texts = ["a", "b", "c", "d", "e"]
    fake, store = _build(tmp_path, "P", texts)
    retriever = Retriever(embedding_engine=fake, milvus_store=store)
    results = retriever.retrieve("P", "a", top_k=2)
    assert len(results) == 2


def test_policy_isolation_in_retriever(tmp_path) -> None:
    # 两个保单使用完全相同文本，但检索必须只返回目标保单
    store = MilvusStore(
        uri=str(tmp_path / "shared.db"),
        dimension=1024,
        metric_type="COSINE",
        collection_name="pc",
    )
    _build(tmp_path, "P", ["宽限期是60日", "等待期是90日"], store=store)
    _build(tmp_path, "Q", ["宽限期是60日", "等待期是90日"], store=store)

    fake = FakeEmbeddingEngine()
    retriever = Retriever(embedding_engine=fake, milvus_store=store)
    results = retriever.retrieve("P", "宽限期是60日", top_k=5)
    assert len(results) >= 1
    assert all(r.policy_id == "P" for r in results)
    assert all(r.chunk_id.startswith("P-") for r in results)
