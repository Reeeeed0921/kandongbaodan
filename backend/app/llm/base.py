"""Phase 8B — Answer Generator 抽象（可插拔 Provider）。

上层（RAG pipeline / API）只依赖 AnswerGenerator 抽象，
因此切换到 cloud / self-hosted / 其它 provider 时不需要改写调用方。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.evidence import EvidencePack, GroundedAnswer


class AnswerGenerator(ABC):
    """把「查询 + 证据包」收敛成带引用的合同回答（GroundedAnswer）。"""

    @abstractmethod
    def generate(self, query: str, pack: EvidencePack) -> GroundedAnswer:
        """基于证据包生成回答。具体实现不得臆造合同事实。"""
        raise NotImplementedError

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider 名称（用于响应 / 报告，便于排查）。"""
        raise NotImplementedError


class RAGGenerationError(RuntimeError):
    """生成层受控错误：结构化输出校验失败且重试后仍无效。

    API 层捕获后返回 502，不向外暴露内部细节或 API Key。
    """
