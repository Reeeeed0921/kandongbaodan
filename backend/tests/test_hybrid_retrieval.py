"""Hybrid（Dense + Sparse）检索测试（默认 pytest 即可运行，不加载真实模型）。

使用 ``FakeHybridEmbeddingEngine`` + 临时目录的 ``HybridMilvusStore``，覆盖：
    A. hybrid schema（dense_vector FLOAT_VECTOR + sparse_vector SPARSE_FLOAT_VECTOR）
    B. 插入 + dense / sparse / hybrid 三种检索
    C. top_k / 元数据 / policy 过滤 / 删除 / 幂等 / 持久化
    D. RRF 融合行为（dense 第 1 与 sparse 第 1 不同时，融合结果 blend）
    E. HybridRetriever 端到端 mode 路由（dense/sparse/hybrid）

真实 BGE-M3 + 真实 Milvus hybrid smoke 由 ``test_hybrid_real_smoke`` 在
``KDBD_HYBRID_EMBEDDING_SMOKE=1`` 门控下运行（需镜像环境变量）。
"""

from __future__ import annotations

import os

import pytest

from app.embeddings.hybrid_embedding_engine import FakeHybridEmbeddingEngine
from app.retrieval.retriever import HybridRetriever
from app.services.document_indexer import HybridDocumentIndexerService
from app.vector_store.milvus_store import HybridMilvusStore

HYBRID_SMOKE = os.environ.get("KDBD_HYBRID_EMBEDDING_SMOKE") == "1"


def _make_store(tmp_path, dim=8, coll="hy"):
    return HybridMilvusStore(
        uri=str(tmp_path / "test_hybrid.db"),
        collection_name=coll,
        dimension=dim,
        metric_type="COSINE",
        sparse_metric_type="IP",
        rrf_k=60,
    )


def _fake_records(engine: FakeHybridEmbeddingEngine, policy_id: str, texts):
    embs = engine.embed_documents(list(texts))
    recs = []
    for i, t in enumerate(texts):
        recs.append(
            {
                "chunk_id": f"{policy_id}-c{i:05d}",
                "policy_id": policy_id,
                "source_file": "o.pdf",
                "page_start": (i % 10) + 1,
                "page_end": (i % 10) + 2,
                "text": t,
                "dense_vector": embs.dense[i].tolist(),
                "sparse_vector": embs.sparse[i],
            }
        )
    return recs


# --------------------------------------------------------------------------- #
# A. hybrid schema
# --------------------------------------------------------------------------- #
def test_hybrid_schema_has_dense_and_sparse_fields(tmp_path) -> None:
    store = _make_store(tmp_path)
    store.ensure_collection()
    assert store.client.has_collection(store.collection_name) is True
    desc = store.client.describe_collection(store.collection_name)
    field_types = {f["name"]: f["type"] for f in desc["fields"]}
    from pymilvus import DataType

    assert field_types.get("dense_vector") == DataType.FLOAT_VECTOR
    assert field_types.get("sparse_vector") == DataType.SPARSE_FLOAT_VECTOR


# --------------------------------------------------------------------------- #
# B. insert + 三种检索
# --------------------------------------------------------------------------- #
def test_hybrid_insert_and_dense_search(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, sparse_nnz=4, vocab=64, seed=0)
    store = _make_store(tmp_path, dim=8)
    texts = ["宽限期是60日", "等待期是90日", "现金价值定义"]
    recs = _fake_records(engine, "A", texts)
    store.index_policy("A", recs)

    q = engine.embed_query(texts[0])
    hits = store.dense_search("A", q.dense.tolist(), top_k=3)
    assert len(hits) == 3
    assert hits[0]["chunk_id"] == recs[0]["chunk_id"]


def test_hybrid_sparse_search(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, sparse_nnz=4, vocab=64, seed=0)
    store = _make_store(tmp_path, dim=8)
    texts = ["宽限期是60日", "等待期是90日", "现金价值定义"]
    recs = _fake_records(engine, "A", texts)
    store.index_policy("A", recs)

    q = engine.embed_query(texts[1])
    hits = store.sparse_search("A", q.sparse, top_k=3)
    # sparse(IP) 只返回非零内积命中的 chunk，数量可能 < top_k；核心是相关 chunk 排在最前
    assert len(hits) >= 1
    assert hits[0]["chunk_id"] == recs[1]["chunk_id"]


def test_hybrid_search_returns_and_ranks(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, sparse_nnz=4, vocab=64, seed=0)
    store = _make_store(tmp_path, dim=8)
    texts = ["宽限期是60日", "等待期是90日", "现金价值定义", "免赔额说明", "犹豫期15日"]
    recs = _fake_records(engine, "A", texts)
    store.index_policy("A", recs)

    q = engine.embed_query(texts[0])
    hits = store.hybrid_search("A", q.dense.tolist(), q.sparse, top_k=5)
    assert len(hits) == 5
    # store 层按分数降序返回，无 rank 键；顺序即排名
    assert hits[0]["chunk_id"] == recs[0]["chunk_id"]


# --------------------------------------------------------------------------- #
# C. top_k / 元数据 / policy 过滤 / 删除 / 幂等 / 持久化
# --------------------------------------------------------------------------- #
def test_hybrid_top_k(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    texts = [f"内容编号 {i}" for i in range(8)]
    store.index_policy("A", _fake_records(engine, "A", texts))
    q = engine.embed_query("内容编号 0")
    hits = store.hybrid_search("A", q.dense.tolist(), q.sparse, top_k=3)
    assert len(hits) == 3


def test_hybrid_metadata_returned(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    recs = _fake_records(engine, "A", ["宽限期是60日", "等待期是90日"])
    store.index_policy("A", recs)
    q = engine.embed_query("宽限期是60日")
    hits = store.dense_search("A", q.dense.tolist(), top_k=1)
    h = hits[0]
    for key in ("chunk_id", "policy_id", "text", "page_start", "page_end", "source_file", "score"):
        assert key in h, f"缺少字段 {key}"
    assert h["policy_id"] == "A"
    assert isinstance(h["page_start"], int)


def test_hybrid_policy_isolation(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    # A 与 B 文本完全相同，但检索必须只返回目标保单
    recs_a = _fake_records(engine, "A", ["宽限期是60日", "等待期是90日"])
    recs_b = _fake_records(engine, "B", ["宽限期是60日", "等待期是90日"])
    store.index_policy("A", recs_a)
    store.index_policy("B", recs_b)

    q = engine.embed_query("宽限期是60日")
    hits = store.hybrid_search("A", q.dense.tolist(), q.sparse, top_k=5)
    assert len(hits) == 2
    assert all(h["policy_id"] == "A" for h in hits)
    assert all(h["chunk_id"].startswith("A-") for h in hits)


def test_hybrid_idempotent_reindex(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    recs = _fake_records(engine, "A", ["宽限期是60日", "等待期是90日", "现金价值定义"])
    store.index_policy("A", recs)
    store.index_policy("A", recs)  # 重复索引
    assert store.count_entities("A") == 3


def test_hybrid_delete_policy(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    store.index_policy("A", _fake_records(engine, "A", ["a", "b", "c"]))
    store.index_policy("B", _fake_records(engine, "B", ["d", "e", "f"]))
    assert store.count_entities("A") == 3
    store.delete_policy("A")
    assert store.count_entities("A") == 0
    assert store.count_entities("B") == 3


def test_hybrid_persistence_across_reopen(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    store.index_policy("A", _fake_records(engine, "A", ["a", "b", "c"]))
    store.close()

    store2 = _make_store(tmp_path, dim=8)
    assert store2.count_entities("A") == 3
    q = engine.embed_query("a")
    hits = store2.dense_search("A", q.dense.tolist(), top_k=3)
    assert len(hits) == 3


# --------------------------------------------------------------------------- #
# D. RRF 融合行为（手工向量，确定性）
#     dense 排名：B(1) C(2) D(3) E(4) A(5)
#     sparse 排名：A(1) B(2) C(3) D(4) E(5)
#     → hybrid（RRF）应把 dense 第1(B) 放在最前，但把 sparse 第1(A) 提升到前段
#       （纯 dense 下 A 排最后）。
# --------------------------------------------------------------------------- #
def _rrf_records():
    # 5 维 dense，query_dense = [1,0,0,0,0]
    dense = {
        "B": [1.0, 0.0, 0.0, 0.0, 0.0],   # cos=1.0  -> dense r1
        "C": [0.8, 0.6, 0.0, 0.0, 0.0],   # cos=0.8  -> dense r2
        "D": [0.6, 0.0, 0.8, 0.0, 0.0],   # cos=0.6  -> dense r3
        "E": [0.4, 0.0, 0.0, 0.9165, 0.0],  # cos=0.4 -> dense r4
        "A": [0.0, 1.0, 0.0, 0.0, 0.0],   # cos=0.0  -> dense r5
    }
    # sparse：query_sparse = {0:1.0}
    sparse = {
        "A": {0: 1.0},    # IP=1.0 -> sparse r1
        "B": {0: 0.1},    # IP=0.1 -> sparse r2
        "C": {0: 0.05},   # IP=0.05 -> sparse r3
        "D": {0: 0.03},   # IP=0.03 -> sparse r4
        "E": {0: 0.01},   # IP=0.01 -> sparse r5
    }
    recs = []
    for cid in ["A", "B", "C", "D", "E"]:
        recs.append(
            {
                "chunk_id": f"P-c_{cid}",
                "policy_id": "P",
                "source_file": "o.pdf",
                "page_start": 1,
                "page_end": 2,
                "text": f"chunk {cid}",
                "dense_vector": dense[cid],
                "sparse_vector": sparse[cid],
            }
        )
    return recs, [1.0, 0.0, 0.0, 0.0, 0.0], {0: 1.0}


def test_hybrid_rrf_blends_dense_and_sparse(tmp_path) -> None:
    store = _make_store(tmp_path, dim=5)
    recs, q_dense, q_sparse = _rrf_records()
    store.index_policy("P", recs)

    dense_hits = store.dense_search("P", q_dense, top_k=5)
    hybrid_hits = store.hybrid_search("P", q_dense, q_sparse, top_k=5)

    dense_ids = [h["chunk_id"] for h in dense_hits]
    hybrid_ids = [h["chunk_id"] for h in hybrid_hits]

    # dense 第 1 必须是 B
    assert dense_ids[0] == "P-c_B"
    # 纯 dense 下 A 落在最后
    assert dense_ids[-1] == "P-c_A"

    # hybrid 第 1 仍是 dense 第 1（B 在两种排序里都靠前）
    assert hybrid_ids[0] == "P-c_B"
    # 但 sparse 第 1（A）被融合提升到前段（<=3），高于纯 dense 的最后一名
    a_rank = hybrid_ids.index("P-c_A") + 1
    assert a_rank <= 3, f"RRF 未把 sparse 第1(A) 提升到前段：{hybrid_ids}"


# --------------------------------------------------------------------------- #
# E. HybridRetriever 端到端 mode 路由
# --------------------------------------------------------------------------- #
def test_hybrid_retriever_modes_routing(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    texts = ["宽限期是60日", "等待期是90日", "现金价值定义"]
    store.index_policy("A", _fake_records(engine, "A", texts))
    retriever = HybridRetriever(embedding_engine=engine, milvus_store=store)

    # 三种模式共用同一次 embed_query，不存在差异 preprocessing
    for mode in ("dense", "sparse", "hybrid"):
        results = retriever.retrieve("A", "宽限期是60日", top_k=3, mode=mode)
        # sparse(IP) 命中的非零 chunk 可能少于 top_k，故只保证 >=1
        assert len(results) >= 1
        assert results[0].chunk_id == "A-c00000"
        # rank 从 1 顺序编号
        assert [r.rank for r in results] == list(range(1, len(results) + 1))

    # 非法 mode 应报错
    import pytest as _pytest

    with _pytest.raises(ValueError):
        retriever.retrieve("A", "宽限期是60日", mode="bogus")


def test_hybrid_indexer_and_retriever_integration(tmp_path) -> None:
    engine = FakeHybridEmbeddingEngine(dim=8, seed=0)
    store = _make_store(tmp_path, dim=8)
    indexer = HybridDocumentIndexerService(
        embedding_engine=engine, milvus_store=store, parsed_dir=tmp_path
    )
    # 写入临时 chunks.json 再索引
    from app.schemas.chunk import ChunkedDocument, DocumentChunk

    pid = "INT"
    d = tmp_path / pid
    d.mkdir(parents=True, exist_ok=True)
    chunks = ChunkedDocument(
        policy_id=pid,
        source_file="o.pdf",
        chunk_count=3,
        chunk_size=800,
        chunk_overlap=120,
        chunks=[
            DocumentChunk(
                chunk_id=f"{pid}-c{i:05d}",
                text=t,
                character_count=len(t),
                page_start=1,
                page_end=2,
            )
            for i, t in enumerate(["宽限期是60日", "等待期是90日", "现金价值定义"])
        ],
    )
    (d / "chunks.json").write_text(
        chunks.model_dump_json(), encoding="utf-8"
    )

    n = indexer.index_policy(pid)
    assert n == 3
    assert store.count_entities(pid) == 3

    retriever = HybridRetriever(embedding_engine=engine, milvus_store=store)
    results = retriever.retrieve(pid, "宽限期是60日", top_k=3, mode="hybrid")
    assert results[0].chunk_id == f"{pid}-c00000"


# --------------------------------------------------------------------------- #
# 真实 BGE-M3 + 真实 Milvus hybrid smoke（门控）
# --------------------------------------------------------------------------- #
@pytest.mark.hybrid_smoke
def test_hybrid_real_smoke(tmp_path) -> None:
    if not HYBRID_SMOKE:
        pytest.skip("需要 KDBD_HYBRID_EMBEDDING_SMOKE=1 与可下载的 BAAI/bge-m3")
    from app.embeddings.hybrid_embedding_engine import build_hybrid_embedding_engine

    engine = build_hybrid_embedding_engine()
    texts = ["宽限期是六十日", "等待期是九十日", "现金价值的定义与计算方式"]
    emb = engine.embed_documents(texts)

    # dense：1024 维、归一化、有限、非零
    assert emb.dense.shape == (3, 1024)
    assert engine.check_vector(emb.dense[0])
    # BGE-M3 dense 默认归一化
    import numpy as np

    norms = np.linalg.norm(emb.dense, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-3)

    # sparse：非空、int 键 >=0、有限值、确定性
    assert len(emb.sparse) == 3
    for sp in emb.sparse:
        assert engine.check_sparse(sp)
    emb2 = engine.embed_documents(texts)
    assert emb2.sparse[0] == emb.sparse[0]  # 确定性

    # 真实 Milvus hybrid 写 + 三种检索
    store = _make_store(tmp_path, dim=1024)
    recs = []
    for i, t in enumerate(texts):
        recs.append(
            {
                "chunk_id": f"A-c{i:05d}",
                "policy_id": "A",
                "source_file": "o.pdf",
                "page_start": 1,
                "page_end": 2,
                "text": t,
                "dense_vector": emb.dense[i].tolist(),
                "sparse_vector": emb.sparse[i],
            }
        )
    store.index_policy("A", recs)
    assert store.count_entities("A") == 3

    q = engine.embed_query(texts[0])
    for mode in ("dense", "sparse", "hybrid"):
        if mode == "dense":
            hits = store.dense_search("A", q.dense.tolist(), top_k=3)
        elif mode == "sparse":
            hits = store.sparse_search("A", q.sparse, top_k=3)
        else:
            hits = store.hybrid_search("A", q.dense.tolist(), q.sparse, top_k=3)
        assert len(hits) >= 1
        assert hits[0]["chunk_id"] == "A-c00000"
