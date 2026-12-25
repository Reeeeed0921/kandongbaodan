"""检索相关 API 接口测试（/index、/search）。

默认 pytest 运行：用 FakeEmbeddingEngine + 临时 Milvus + 临时 parsed 目录，
不走真实模型，也不污染 data/。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_indexer, get_retriever
from app.chunking.chunker import chunk_document
from app.embeddings.embedding_engine import FakeEmbeddingEngine
from app.main import app
from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.vector_store.milvus_store import MilvusStore


def _write_chunks(tmp_path: Path, policy_id: str) -> None:
    chunks = ChunkedDocument(
        policy_id=policy_id,
        source_file="o.pdf",
        chunk_count=3,
        chunk_size=800,
        chunk_overlap=120,
        chunks=[
            DocumentChunk(
                chunk_id=f"{policy_id}-c{i:05d}",
                text=t,
                character_count=len(t),
                page_start=(i % 5) + 1,
                page_end=(i % 5) + 2,
            )
            for i, t in enumerate(["宽限期是60日", "等待期是90日", "现金价值定义"])
        ],
    )
    d = tmp_path / policy_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "chunks.json").write_text(
        json.dumps(chunks.model_dump(), ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture()
def client(tmp_path: Path):
    policy_id = str(uuid.uuid4())
    _write_chunks(tmp_path, policy_id)

    fake = FakeEmbeddingEngine()
    store = MilvusStore(
        uri=str(tmp_path / "test_api.db"),
        dimension=1024,
        metric_type="COSINE",
        collection_name="pc",
    )

    def _indexer():
        from app.services.document_indexer import DocumentIndexerService

        return DocumentIndexerService(
            embedding_engine=fake, milvus_store=store, parsed_dir=tmp_path
        )

    def _retriever():
        from app.retrieval.retriever import Retriever

        return Retriever(embedding_engine=fake, milvus_store=store)

    app.dependency_overrides[get_indexer] = _indexer
    app.dependency_overrides[get_retriever] = _retriever

    with TestClient(app) as test_client:
        yield test_client, policy_id

    app.dependency_overrides.clear()


def test_index_endpoint(client) -> None:
    test_client, policy_id = client
    resp = test_client.post(f"/api/v1/policies/{policy_id}/index")
    assert resp.status_code == 200
    body = resp.json()
    assert body["policy_id"] == policy_id
    assert body["indexed_chunks"] == 3
    assert body["status"] == "indexed"


def test_search_endpoint(client) -> None:
    test_client, policy_id = client
    # 先索引
    idx = test_client.post(f"/api/v1/policies/{policy_id}/index")
    assert idx.status_code == 200
    # 再检索
    resp = test_client.post(
        f"/api/v1/policies/{policy_id}/search",
        json={"query": "宽限期是60日", "top_k": 3},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["policy_id"] == policy_id
    assert body["top_k"] == 3
    assert len(body["results"]) >= 1
    assert all(r["policy_id"] == policy_id for r in body["results"])
    # 最相似排第一
    assert body["results"][0]["chunk_id"] == f"{policy_id}-c00000"
    assert body["results"][0]["rank"] == 1
    assert isinstance(body["results"][0]["score"], (int, float))


def test_search_empty_query_400(client) -> None:
    test_client, policy_id = client
    resp = test_client.post(
        f"/api/v1/policies/{policy_id}/search", json={"query": "   "}
    )
    assert resp.status_code == 400


def test_index_missing_policy_404(tmp_path: Path) -> None:
    fake = FakeEmbeddingEngine()
    store = MilvusStore(
        uri=str(tmp_path / "missing.db"),
        dimension=1024,
        metric_type="COSINE",
        collection_name="pc",
    )
    from app.services.document_indexer import DocumentIndexerService

    def _indexer():
        return DocumentIndexerService(
            embedding_engine=fake, milvus_store=store, parsed_dir=tmp_path
        )

    app.dependency_overrides[get_indexer] = _indexer
    with TestClient(app) as test_client:
        pid = str(uuid.uuid4())
        resp = test_client.post(f"/api/v1/policies/{pid}/index")
        assert resp.status_code == 404
    app.dependency_overrides.clear()
