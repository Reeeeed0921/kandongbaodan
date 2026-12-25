"""Embedding 引擎测试。

默认 pytest 只跑 FakeEmbeddingEngine（不下载模型、不加载 torch）。
真实 BGE-M3 由 @pytest.mark.embedding_smoke + 环境变量 KDBD_EMBEDDING_SMOKE=1 门控。
"""

import os

import numpy as np
import pytest

from app.embeddings.embedding_engine import (
    BgeM3EmbeddingEngine,
    FakeEmbeddingEngine,
)

SMOKE = os.environ.get("KDBD_EMBEDDING_SMOKE") == "1"


# --------------------------------------------------------------------------- #
# FakeEmbeddingEngine（默认运行，无需模型）
# --------------------------------------------------------------------------- #
def test_fake_dimension() -> None:
    assert FakeEmbeddingEngine(dimension=1024).dimension == 1024


def test_fake_deterministic() -> None:
    e = FakeEmbeddingEngine()
    a = e.embed_documents(["宽限期是多少天？", "等待期多久"])[0]
    b = e.embed_documents(["宽限期是多少天？"])[0]
    assert a == b  # 同一文本始终映射同一向量


def test_fake_shape_and_finite() -> None:
    e = FakeEmbeddingEngine()
    vecs = e.embed_documents(["hello", "world"])
    assert len(vecs) == 2
    for v in vecs:
        assert len(v) == 1024
        assert all(np.isfinite(v))
        assert not all(x == 0.0 for x in v)  # 非全零


def test_fake_query_matches_doc_for_identical_text() -> None:
    e = FakeEmbeddingEngine()
    doc_vec = e.embed_documents(["相同的句子"])[0]
    q_vec = e.embed_query("相同的句子")
    assert doc_vec == q_vec


def test_fake_unit_norm() -> None:
    e = FakeEmbeddingEngine()
    v = np.asarray(e.embed_query("单位向量"), dtype=np.float64)
    assert abs(float(np.linalg.norm(v)) - 1.0) < 1e-9


# --------------------------------------------------------------------------- #
# 真实 BGE-M3（门控）
# --------------------------------------------------------------------------- #
@pytest.mark.embedding_smoke
def test_bge_m3_smoke() -> None:
    if not SMOKE:
        pytest.skip("需要 KDBD_EMBEDDING_SMOKE=1 与可下载的 BAAI/bge-m3")

    engine = BgeM3EmbeddingEngine()
    docs = engine.embed_documents(
        ["宽限期是多少天？", "等待期是多久？", "现金价值怎么算？"]
    )
    query = engine.embed_query("忘记交保费保险还有效吗")

    # 维度必须为 1024
    assert len(docs) == 3
    assert len(query) == 1024
    for v in docs:
        assert len(v) == 1024
        assert all(np.isfinite(v))
        assert not all(x == 0.0 for x in v)

    # 语义合理性（不写死浮点阈值）：
    # “忘记交保费” 与 “宽限期” 的相似度，应明显高于与 “阿尔茨海默病” 的相似度。
    grace = engine.embed_query("保险费宽限期")
    alz = engine.embed_query("严重阿尔茨海默病定义")

    def cos(x, y):
        a, b = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

    sim_forget_grace = cos(query, grace)
    sim_forget_alz = cos(query, alz)
    assert sim_forget_grace > sim_forget_alz
