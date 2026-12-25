"""Hybrid（Dense + Sparse）Embedding 抽象与实现。

Phase 7A 引入：BGE-M3 同时产出
    - dense 向量（1024 维，归一化）
    - sparse 向量（词汇表维度的词权字典）

与 Phase 6 的 `embedding_engine.py`（仅 dense）并存，互不覆盖。
Phase 6 dense baseline 仍由 `BgeM3EmbeddingEngine` 复现。

设计要点：
    - 模型只加载一次（惰性 + 模块级单例）。
    - 默认 pytest 不加载真实 BGE-M3；测试用 `FakeHybridEmbeddingEngine`。
    - 真实模型仅在 `KDBD_HYBRID_EMBEDDING_SMOKE=1` 下加载。
    - Apple Silicon：device="cpu"、use_fp16=False（稳定优先，不强行 MPS/fp16）。
    - sparse 输出统一转为 `Dict[int, float]`（Milvus SPARSE_FLOAT_VECTOR 直接可用）。
"""

from __future__ import annotations

import hashlib
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from app.config import settings


@dataclass
class HybridEmbedding:
    """单条文本的 hybrid 向量。"""

    dense: np.ndarray  # shape (dim,)
    sparse: Dict[int, float]  # {token_index: weight}


@dataclass
class HybridEmbeddings:
    """批量 hybrid 向量。"""

    dense: np.ndarray  # shape (n, dim)
    sparse: List[Dict[int, float]] = field(default_factory=list)  # n 个稀疏字典


class HybridEmbeddingEngine(ABC):
    """Hybrid embedding 抽象基类。"""

    dimension: int = 1024
    sparse_dim: Optional[int] = None  # 词表维度；真实模型加载后可得

    @abstractmethod
    def embed_documents(self, texts: List[str]) -> HybridEmbeddings:
        """批量编码文档。"""

    @abstractmethod
    def embed_query(self, text: str) -> HybridEmbedding:
        """编码单条查询。"""

    # ------------------------------------------------------------------ #
    # 校验辅助（供 smoke 测试复用）
    # ------------------------------------------------------------------ #
    def check_vector(self, vec: np.ndarray) -> bool:
        if vec is None or vec.size == 0:
            return False
        if not np.all(np.isfinite(vec)):
            return False
        if not np.any(vec != 0):
            return False
        return True

    def check_sparse(self, sp: Dict[int, float]) -> bool:
        if not sp:
            return False
        for k, v in sp.items():
            if not isinstance(k, int) or k < 0:
                return False
            if not np.isfinite(v):
                return False
        return True

    def check_batch(self, he: HybridEmbeddings) -> bool:
        if he.dense is None or he.dense.shape[0] == 0:
            return False
        if len(he.sparse) != he.dense.shape[0]:
            return False
        for i in range(he.dense.shape[0]):
            if not self.check_vector(he.dense[i]):
                return False
            if not self.check_sparse(he.sparse[i]):
                return False
        return True


def _apply_flagembedding_snapshot_patch() -> None:
    """Milvus 镜像（hf-mirror.com）缺少仓库内的 macOS 产物 `imgs/.DS_Store`，
    导致 FlagEmbedding 的 snapshot_download 拉全量文件时 403 失败。

    这里只做一件事：让 snapshot_download 跳过 `*.DS_Store`，
    不改变模型、不替换权重、不影响任何推理行为。属于镜像产物缺失的兜底。
    """
    try:
        import FlagEmbedding.finetune.embedder.encoder_only.m3.runner as _r  # type: ignore
    except Exception:
        return
    _orig = getattr(_r, "snapshot_download", None)
    if _orig is None or getattr(_r, "_kdbd_patched", False):
        return

    def _patched(repo_id, **kwargs):
        kwargs.setdefault("ignore_patterns", [])
        if "*.DS_Store" not in kwargs["ignore_patterns"]:
            kwargs["ignore_patterns"].append("*.DS_Store")
        return _orig(repo_id, **kwargs)

    _r.snapshot_download = _patched
    _r._kdbd_patched = True


class BgeM3HybridEmbeddingEngine(HybridEmbeddingEngine):
    """基于 `pymilvus.model.hybrid.BGEM3EmbeddingFunction` 的真实 BGE-M3 hybrid 引擎。

    输出：
        dense  -> (n, 1024) 归一化向量
        sparse -> n 个 {token_index: weight} 字典（来自 BGE-M3 lexical_weights）
    """

    def __init__(
        self,
        model_name: str | None = None,
        device: str = "cpu",
        use_fp16: bool = False,
    ) -> None:
        self.model_name = model_name or settings.embedding_model_name
        self.device = device
        self.use_fp16 = use_fp16
        self._ef = None

    def _load(self):
        if self._ef is not None:
            return
        _apply_flagembedding_snapshot_patch()
        from pymilvus.model.hybrid import BGEM3EmbeddingFunction

        self._ef = BGEM3EmbeddingFunction(
            model_name=self.model_name,
            device=self.device,
            use_fp16=self.use_fp16,
            return_colbert_vecs=False,
        )
        # BGEM3EmbeddingFunction.dim["sparse"] == len(tokenizer)
        try:
            self.sparse_dim = int(self._ef.dim["sparse"])
        except Exception:
            self.sparse_dim = None

    def _to_sparse_dicts(self, sparse_matrix) -> List[Dict[int, float]]:
        out: List[Dict[int, float]] = []
        n = sparse_matrix.shape[0]
        for i in range(n):
            row = sparse_matrix[i].tocoo()
            out.append({int(row.col[j]): float(row.data[j]) for j in range(row.nnz)})
        return out

    def embed_documents(self, texts: List[str]) -> HybridEmbeddings:
        self._load()
        out = self._ef(list(texts))
        dense = np.asarray(out["dense"], dtype=np.float32)
        sparse = self._to_sparse_dicts(out["sparse"])
        return HybridEmbeddings(dense=dense, sparse=sparse)

    def embed_query(self, text: str) -> HybridEmbedding:
        self._load()
        out = self._ef([text])
        dense = np.asarray(out["dense"][0], dtype=np.float32)
        row = out["sparse"][0].tocoo()
        sparse = {int(row.col[j]): float(row.data[j]) for j in range(row.nnz)}
        return HybridEmbedding(dense=dense, sparse=sparse)


class FakeHybridEmbeddingEngine(HybridEmbeddingEngine):
    """确定性 fake hybrid 引擎，供默认 pytest 使用（不下载/不加载真实模型）。

    - dense：由文本 sha256 种子生成高斯向量后单位归一化，query==doc 时一致。
    - sparse：由文本哈希派生固定数量的非零词权字典，保证非负、有限、确定性。
    """

    def __init__(
        self,
        dim: int = 8,
        sparse_nnz: int = 4,
        vocab: int = 64,
        seed: int = 0,
    ) -> None:
        self.dimension = dim
        self.sparse_dim = vocab
        self._sparse_nnz = sparse_nnz
        self._vocab = vocab
        self._seed = seed
        rng = np.random.default_rng(seed)
        self._basis = rng.standard_normal((dim, dim))
        self._basis, _ = np.linalg.qr(self._basis)

    def _hash_text(self, text: str) -> int:
        return int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16)

    def _dense_for(self, text: str) -> np.ndarray:
        h = self._hash_text(text)
        rng = np.random.default_rng((self._seed * 1000003 + h) & 0xFFFFFFFF)
        raw = rng.standard_normal(self.dimension)
        norm = np.linalg.norm(raw)
        if norm == 0:
            raw[0] = 1.0
            norm = 1.0
        return (raw / norm).astype(np.float32)

    def _sparse_for(self, text: str) -> Dict[int, float]:
        h = self._hash_text(text)
        rng = np.random.default_rng((self._seed * 7919 + h) & 0xFFFFFFFF)
        indices = rng.choice(self._vocab, size=self._sparse_nnz, replace=False)
        weights = rng.random(self._sparse_nnz) + 0.1
        return {int(i): float(w) for i, w in zip(indices, weights)}

    def embed_documents(self, texts: List[str]) -> HybridEmbeddings:
        dense = np.stack([self._dense_for(t) for t in texts]).astype(np.float32)
        sparse = [self._sparse_for(t) for t in texts]
        return HybridEmbeddings(dense=dense, sparse=sparse)

    def embed_query(self, text: str) -> HybridEmbedding:
        return HybridEmbedding(dense=self._dense_for(text), sparse=self._sparse_for(text))


_DEFAULT_HYBRID_ENGINE: Optional[HybridEmbeddingEngine] = None


def build_hybrid_embedding_engine() -> HybridEmbeddingEngine:
    """返回真实 BGE-M3 hybrid 引擎（惰性单例）。

    默认 pytest 不允许调用本函数加载真实模型；真实加载仅发生在
    `KDBD_HYBRID_EMBEDDING_SMOKE=1` 门控的测试/脚本中。
    """
    global _DEFAULT_HYBRID_ENGINE
    if _DEFAULT_HYBRID_ENGINE is None:
        _DEFAULT_HYBRID_ENGINE = BgeM3HybridEmbeddingEngine(
            device="cpu", use_fp16=False
        )
    return _DEFAULT_HYBRID_ENGINE
