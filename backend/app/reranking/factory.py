"""Reranker 工厂：根据 config.reranker_provider 构建对应实现。

切换 provider（local_bge → 未来 cloud）只改 config，pipeline / API 不动。
上层应只依赖 build_reranker() 返回的 Reranker 抽象。
"""

from __future__ import annotations

from typing import Optional

from app.config import settings
from app.reranking.base import Reranker


class RerankerProviderError(ValueError):
    """未知/未实现的 reranker provider。"""


def build_reranker(provider: Optional[str] = None, **kwargs) -> Reranker:
    """按 provider 名称构建 Reranker 实现。

    Args:
        provider: 覆盖 settings.reranker_provider（用于测试注入）。
        **kwargs: 透传给具体实现的构造参数（如 model_name / device）。

    Returns:
        实现了 Reranker 抽象的具体实例。

    Raises:
        RerankerProviderError: provider 未实现或未知（fail fast）。
    """
    provider = provider or settings.reranker_provider

    if provider == "local_bge":
        from app.reranking.local_bge import LocalBGEReranker

        return LocalBGEReranker(**kwargs)

    if provider == "siliconflow":
        # Phase 9.6：真实 SiliconFlow 云端 reranker（同模型 bge-reranker-v2-m3）。
        # API Key 惰性从环境变量读取；失败时不回落本地模型，改用 RRF 原始排名。
        from app.reranking.siliconflow import SiliconFlowReranker

        return SiliconFlowReranker(**kwargs)

    if provider == "cloud":
        # 未来云端 reranker：本阶段仅预留接口（见 app/reranking/cloud.py），
        # 不实现、不调用任何真实外部 API。
        raise RerankerProviderError(
            "cloud reranker provider 尚未实现：本阶段仅预留接口，不调用外部 API"
        )

    raise RerankerProviderError(
        f"未知 reranker provider：{provider!r}（可选：local_bge / siliconflow）"
    )
