"""MilvusStore 测试（使用临时目录的 Milvus Lite，不污染正式 data/）。

覆盖：A.建表 B.插入 C.检索返回 D.top_k E.元数据完整 F.policy 过滤
      G.delete_policy H.幂等重索引 I.持久化 J.临时库不污染正式 data/
"""

from __future__ import annotations

import numpy as np
import pytest

from app.vector_store.milvus_store import MilvusStore


def _make_store(tmp_path, dim=4, coll="pc"):
    return MilvusStore(
        uri=str(tmp_path / "test_milvus.db"),
        collection_name=coll,
        dimension=dim,
        metric_type="COSINE",
    )


def _recs(policy_id, n, vec_fn):
    return [
        {
            "chunk_id": f"{policy_id}-c{i:05d}",
            "policy_id": policy_id,
            "source_file": "o.pdf",
            "page_start": (i % 10) + 1,
            "page_end": (i % 10) + 2,
            "text": f"{policy_id} chunk {i}",
            "dense_vector": vec_fn(i),
        }
        for i in range(n)
    ]


def _rng_recs(policy_id, n, seed=0):
    rng = np.random.default_rng(seed)
    return _recs(policy_id, n, lambda i: rng.standard_normal(4).tolist())


# A. collection 创建成功
def test_ensure_collection_creates(tmp_path) -> None:
    store = _make_store(tmp_path)
    store.ensure_collection()
    assert store.client.has_collection(store.collection_name) is True


# B. 插入 3 个 chunk
def test_insert_three_chunks(tmp_path) -> None:
    store = _make_store(tmp_path)
    n = store.index_policy("A", _rng_recs("A", 3))
    assert n == 3
    assert store.count_entities("A") == 3


# C. 按 vector search 能返回结果
def test_vector_search_returns(tmp_path) -> None:
    store = _make_store(tmp_path)
    recs = _rng_recs("A", 3)
    store.index_policy("A", recs)
    q = recs[0]["dense_vector"]
    hits = store.search("A", q, top_k=3)
    assert len(hits) == 3
    assert hits[0]["chunk_id"] == recs[0]["chunk_id"]


# D. top_k 生效
def test_top_k_limits_results(tmp_path) -> None:
    store = _make_store(tmp_path)
    store.index_policy("A", _rng_recs("A", 5))
    hits = store.search("A", [0.1, 0.2, 0.3, 0.4], top_k=2)
    assert len(hits) == 2


# E. metadata 返回完整
def test_metadata_returned(tmp_path) -> None:
    store = _make_store(tmp_path)
    recs = _rng_recs("A", 3)
    store.index_policy("A", recs)
    hits = store.search("A", recs[0]["dense_vector"], top_k=1)
    assert len(hits) == 1
    h = hits[0]
    for key in ("chunk_id", "policy_id", "text", "page_start", "page_end", "source_file", "score"):
        assert key in h
    assert h["chunk_id"] == recs[0]["chunk_id"]
    assert h["policy_id"] == "A"
    assert isinstance(h["page_start"], int)


# F. policy filter 生效（即使 B 向量更相似，搜 A 不能返回 B）
def test_policy_filter_isolation(tmp_path) -> None:
    store = _make_store(tmp_path)
    # A 用随机向量；B 全部用 [1,0,0,0]，并以它作为查询向量
    a_recs = _rng_recs("A", 3)
    b_recs = _recs("B", 3, lambda i: [1.0, 0.0, 0.0, 0.0])
    store.index_policy("A", a_recs)
    store.index_policy("B", b_recs)

    query = [1.0, 0.0, 0.0, 0.0]
    hits = store.search("A", query, top_k=5)
    assert len(hits) == 3  # 只返回 A 的 3 个
    assert all(h["policy_id"] == "A" for h in hits)
    assert not any(h["policy_id"] == "B" for h in hits)


# G. delete_policy 生效
def test_delete_policy(tmp_path) -> None:
    store = _make_store(tmp_path)
    store.index_policy("A", _rng_recs("A", 3))
    store.index_policy("B", _rng_recs("B", 3, seed=1))
    assert store.count_entities("A") == 3
    store.delete_policy("A")
    assert store.count_entities("A") == 0
    assert store.count_entities("B") == 3


# H. 重复 index 不重复数据
def test_idempotent_reindex(tmp_path) -> None:
    store = _make_store(tmp_path)
    recs = _rng_recs("A", 3)
    store.index_policy("A", recs)
    store.index_policy("A", recs)  # 重复索引
    assert store.count_entities("A") == 3


# I. 数据库持久化：关闭 client → 重开 → 数据仍存在
def test_persistence_across_reopen(tmp_path) -> None:
    store = _make_store(tmp_path)
    store.index_policy("A", _rng_recs("A", 3))
    store.index_policy("B", _rng_recs("B", 2, seed=1))
    store.close()

    store2 = _make_store(tmp_path)
    assert store2.count_entities("A") == 3
    assert store2.count_entities("B") == 2
    assert store2.count_entities("missing") == 0
    hits = store2.search("A", [0.1, 0.2, 0.3, 0.4], top_k=3)
    assert len(hits) == 3


def test_filtered_count_reports_query_failure_instead_of_collection_total(tmp_path) -> None:
    store = _make_store(tmp_path)

    class BrokenClient:
        def load_collection(self, _name):
            return None

        def query(self, *_args, **_kwargs):
            raise RuntimeError("filtered query failed")

        def get_collection_stats(self, _name):
            return {"row_count": 7}

    store._client = BrokenClient()
    with pytest.raises(RuntimeError, match="filtered query failed"):
        store.count_entities("missing")


# J. 测试数据库在 tmp_path，不污染正式 data/
def test_uses_tmp_dir_not_real_data(tmp_path) -> None:
    store = _make_store(tmp_path)
    assert "tmp_path" in str(store.uri) or str(tmp_path) in str(store.uri)
    store.index_policy("A", _rng_recs("A", 1))
    real_db = store.uri.replace(str(tmp_path), "")
    assert "data/vector_store" not in str(store.uri)
