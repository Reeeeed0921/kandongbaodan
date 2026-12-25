"""本地 BGE Cross-Encoder Reranker（BAAI/bge-reranker-v2-m3）。

使用 FlagEmbedding 1.4.2 的 FlagReranker：
    pairs  = [(query, passage_i), ...]
    scores = model.compute_score(pairs)   # list[float]，越高越相关

约束（来自 Phase 7B spec）：
    - device="cpu", use_fp16=False（Apple Silicon 稳定性优先；不换小模型、不开 fp16）
    - 不生成 embedding、不访问 Milvus
    - lazy load（首次 rerank 时才加载权重，避免 import 即拉模型）
"""

from __future__ import annotations

import time
from typing import Iterable, List, Optional, Union

from app.config import settings
from app.embeddings.hybrid_embedding_engine import _apply_flagembedding_snapshot_patch
from app.reranking.base import Reranker
from app.schemas.retrieval import RetrievalResult, RerankedResult


def _coerce_scores(raw: Union[float, List, tuple]) -> List[float]:
    """FlagReranker.compute_score 对单对返回标量、对多对返回 list[float]。

    统一成 List[float]，并对可能的嵌套 list 做扁平化。
    """
    if isinstance(raw, (int, float)):
        return [float(raw)]
    out: List[float] = []
    for x in raw:  # type: ignore[union-attr]
        if isinstance(x, (list, tuple)):
            out.extend(float(v) for v in x)
        else:
            out.append(float(x))
    return out


class LocalBGEReranker(Reranker):
    """本地 Cross-Encoder 重排器：BAAI/bge-reranker-v2-m3，通过 FlagReranker 调用。"""

    def __init__(
        self,
        model_name: Optional[str] = None,
        device: Optional[str] = None,
        use_fp16: Optional[bool] = None,
        batch_size: int = 128,
    ) -> None:
        self._model_name = model_name or settings.reranker_model_name
        self._device = device or settings.reranker_device
        self._use_fp16 = settings.reranker_use_fp16 if use_fp16 is None else use_fp16
        self._batch_size = batch_size
        self._model = None
        self.load_sec: Optional[float] = None

    @property
    def name(self) -> str:
        return f"local_bge:{self._model_name}"

    def _load(self) -> None:
        if self._model is not None:
            return
        # 镜像 .DS_Store 兜底 patch（与 embedding engine 共用，幂等安全）。
        _apply_flagembedding_snapshot_patch()
        from FlagEmbedding import FlagReranker

        t0 = time.perf_counter()
        self._model = FlagReranker(
            self._model_name,
            use_fp16=self._use_fp16,
            devices=self._device,
            batch_size=self._batch_size,
        )
        self.load_sec = time.perf_counter() - t0

    def rerank(
        self,
        query: str,
        candidates: List[RetrievalResult],
        top_k: Optional[int] = None,
    ) -> List[RerankedResult]:
        if not candidates:
            return []
        top_k = top_k or settings.reranker_final_k
        self._load()

        pairs: List[tuple] = [(query, c.text) for c in candidates]
        scores = _coerce_scores(self._model.compute_score(pairs, batch_size=self._batch_size))

        # 按 reranker_score 降序排序，重新编号 rank。
        scored = sorted(zip(candidates, scores), key=lambda cs: cs[1], reverse=True)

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
