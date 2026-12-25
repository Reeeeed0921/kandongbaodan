"""Reranker 可插拔 provider 包。

导出：
    Reranker            统一抽象（上层只依赖它）
    RerankedResult      重排结果 schema（实际定义在 app.schemas.retrieval）
    LocalBGEReranker    本地 BGE Cross-Encoder 实现
    build_reranker      工厂：按 config provider 构建
    RerankerProviderError 未知 provider 异常
"""

from app.reranking.base import Reranker
from app.reranking.factory import RerankerProviderError, build_reranker
from app.reranking.local_bge import LocalBGEReranker
from app.schemas.retrieval import RerankedResult

__all__ = [
    "Reranker",
    "RerankedResult",
    "LocalBGEReranker",
    "build_reranker",
    "RerankerProviderError",
]
