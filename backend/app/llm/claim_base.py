"""Phase 9.7 — Claim Verification Generator 抽象（可插拔 Provider）。

与 Phase 8B 的 AnswerGenerator **相互独立**：
- 输入：claim + EvidencePack
- 输出：独立 Schema（ClaimVerificationResult），不复用/不修改 GroundedAnswer

上层（ClaimVerificationPipeline / API）只依赖本抽象，
切换 provider（deepseek / fake / 未来其它）不需要改调用方。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.claim import ClaimVerificationResult
from app.schemas.evidence import EvidencePack


class ClaimVerificationGenerator(ABC):
    """把「销售说法 + 证据包」收敛成带引用的核查结论。"""

    @abstractmethod
    def verify(self, claim: str, pack: EvidencePack) -> ClaimVerificationResult:
        """基于证据包核查销售说法；不得臆造合同事实，不得猜测销售意图。"""
        raise NotImplementedError

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider 名称（用于响应 / 报告）。"""
        raise NotImplementedError

    @property
    def llm_call_count(self) -> int:
        """LLM 调用次数（供报告；fake provider 为 0）。"""
        return 0

    @property
    def structured_retry_count(self) -> int:
        """结构化输出重试次数（供报告）。"""
        return 0


class ClaimVerificationError(RuntimeError):
    """核查生成层受控错误：结构化输出校验失败且重试后仍无效。

    API 层捕获后返回 502，不向外暴露内部细节或 API Key。
    """
