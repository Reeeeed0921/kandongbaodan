"""Embedding 引擎抽象与实现。

职责边界（严格遵守）：
    text / list[text]  →  dense vector(s)

不负责：
    - Milvus / 任何向量库
    - policy_id / 存储
    - FastAPI / HTTP
    - 评测 / chunks.json

第一版固定 BAAI/bge-m3（dense，dim=1024，中文/multilingual）。
后续可在此层扩展 sparse / hybrid，但本阶段只用 dense。

真实模型采用 lazy load + 进程内单例缓存，避免每个 query 重新加载。
FakeEmbeddingEngine 提供确定性向量，供单元测试使用（不下载 2GB 模型）。
"""

from __future__ import annotations

import hashlib
import math
import random
from abc import ABC, abstractmethod
from typing import List


class EmbeddingEngine(ABC):
    """文本 → 稠密向量的统一接口。"""

    dimension: int = 1024

    @abstractmethod
    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """批量编码文档文本，返回与输入等长的向量列表。"""

    @abstractmethod
    def embed_query(self, text: str) -> List[float]:
        """编码单条查询文本，返回单个向量。"""

    def check_vector(self, vec: List[float]) -> List[float]:
        """校验向量维度合法且全为有限数值；返回原向量。"""
        if len(vec) != self.dimension:
            raise ValueError(
                f"embedding 维度不匹配：期望 {self.dimension}，实际 {len(vec)}"
            )
        if not all(math.isfinite(x) for x in vec):
            raise ValueError("embedding 含非有限数值（NaN/inf）")
        return vec


class FakeEmbeddingEngine(EmbeddingEngine):
    """确定性伪随机向量引擎，仅用于单元测试，不依赖任何模型。

    同一文本始终映射到同一单位向量；embed_query 与 embed_documents 对相同
    文本返回同一向量（便于构造可复现的相似度场景）。
    """

    def __init__(self, dimension: int = 1024) -> None:
        self.dimension = dimension

    def _vec(self, text: str) -> List[float]:
        seed = int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16) % (2**32)
        rng = random.Random(seed)
        raw = [rng.gauss(0, 1) for _ in range(self.dimension)]
        norm = math.sqrt(sum(x * x for x in raw)) or 1.0
        return [x / norm for x in raw]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> List[float]:
        return self._vec(text)


class BgeM3EmbeddingEngine(EmbeddingEngine):
    """BAAI/bge-m3 dense embedding 引擎（lazy load + 单例缓存）。

    使用 sentence-transformers 的 SentenceTransformer 加载；输出 L2 归一化的
    稠密向量（dim=1024），使 COSINE 相似度直接等价于点积。
    """

    def __init__(
        self,
        model_name: str = "BAAI/bge-m3",
        batch_size: int = 16,
        device: str | None = "cpu",
    ) -> None:
        self.model_name = model_name
        self.batch_size = batch_size
        self._device = device
        self.dimension = 1024
        self._model = None

    def _load(self):
        if self._model is None:
            # sentence_transformers 在方法内延迟导入，避免默认 pytest 加载重型依赖。
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name, device=self._device)
        return self._model

    def _encode(self, texts: List[str], is_query: bool):
        model = self._load()
        base = dict(
            normalize_embeddings=True,
            convert_to_numpy=True,
            batch_size=self.batch_size,
        )
        try:
            if is_query:
                emb = model.encode(texts, prompt_name="query", **base)
            else:
                emb = model.encode(texts, **base)
        except Exception:
            # 某些版本/模型不支持 prompt_name，回退到无指令编码。
            emb = model.encode(texts, **base)

        # bge-m3 可能直接返回 dense ndarray；个别封装会返回 (dense, sparse, colbert) 元组。
        import numpy as np

        if isinstance(emb, (list, tuple)) and len(emb) >= 1 and hasattr(emb[0], "shape"):
            emb = emb[0]
        return np.asarray(emb, dtype=np.float32)

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        arr = self._encode(texts, is_query=False)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        self.check_vector(arr[0].tolist())
        return arr.tolist()

    def embed_query(self, text: str) -> List[float]:
        arr = self._encode([text], is_query=True)
        self.check_vector(arr[0].tolist())
        return arr[0].tolist()


_DEFAULT_ENGINE: EmbeddingEngine | None = None


def build_embedding_engine(
    model_name: str | None = None,
    batch_size: int | None = None,
) -> EmbeddingEngine:
    """返回进程内共享的真实 BGE-M3 引擎单例（首次调用时加载模型）。"""
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        from app.config import settings

        _DEFAULT_ENGINE = BgeM3EmbeddingEngine(
            model_name=model_name or settings.embedding_model_name,
            batch_size=batch_size or settings.embedding_batch_size,
        )
    return _DEFAULT_ENGINE
