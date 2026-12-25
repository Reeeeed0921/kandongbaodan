"""云端 Reranker provider（预留接口，本阶段不实现外部 API）。

未来实现 `CloudReranker` 时：
    - 仅继承 app.reranking.base.Reranker
    - rerank() 把 `query` + `candidate texts` 通过 HTTP 发给云端，
      再把返回的相关性分数映射回 `RerankedResult`
    - **绝不发送整份 PDF**，只发 query + 已召回的 candidate chunks
    - 生产环境需配套 PII redaction / 数据处理合规审查（本阶段不实现脱敏系统）

本文件只放一个占位实现，证明接口形态，避免后续实现者偏离抽象。
详见 Phase 7B spec item 7 / 21。
"""

from __future__ import annotations

from typing import List, Optional

from app.reranking.base import Reranker
from app.schemas.retrieval import RetrievalResult, RerankedResult


class CloudReranker(Reranker):
    """云端 reranker 占位实现：证明接口形态，未接入任何真实 HTTP 服务。"""

    def __init__(self, *, endpoint: str = "", api_key: str = "", **_kwargs) -> None:
        # 本阶段不发起任何网络请求；仅保存约定字段，避免后续实现者遗漏。
        self.endpoint = endpoint
        self.api_key = api_key

    @property
    def name(self) -> str:
        return "cloud"

    def rerank(
        self,
        query: str,
        candidates: List[RetrievalResult],
        top_k: Optional[int] = None,
    ) -> List[RerankedResult]:
        raise NotImplementedError(
            "CloudReranker 尚未实现：本阶段不调用任何真实云端 reranker API"
        )
