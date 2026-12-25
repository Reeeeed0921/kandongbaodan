"""Reranker 统一抽象（provider-agnostic）。

上层（retrieval pipeline / API）只依赖 `Reranker` 这个抽象，绝不直接 import
具体实现（如 LocalBGEReranker）。未来接入云端 reranker 时，新增一个实现该接口
的类并注册到 factory 即可，pipeline / API / benchmark metric 逻辑都不需要改动。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional

from app.schemas.retrieval import RetrievalResult, RerankedResult


class Reranker(ABC):
    """统一重排接口：把 TopN 候选重排为 TopK 最终列表。

    Reranker 不生成 embedding、不访问 Milvus、不负责候选检索——
    它只接收「query + 候选 chunk 文本」，输出相关性分数并按分数重新排序。
    """

    @abstractmethod
    def rerank(
        self,
        query: str,
        candidates: List[RetrievalResult],
        top_k: Optional[int] = None,
    ) -> List[RerankedResult]:
        """对候选重排并返回 TopK（按 reranker_score 降序、重新编号 rank）。

        Args:
            query: 用户查询。
            candidates: 检索阶段产出的候选（通常来自 HybridRetriever Top10）。
            top_k: 返回条数；缺省用配置 reranker_final_k。

        Returns:
            重新编号后的 RerankedResult 列表（最多 top_k 条）。空候选返回空列表。
        """
        raise NotImplementedError

    @property
    def name(self) -> str:
        """provider 标识，便于日志/报告区分。"""
        return self.__class__.__name__
