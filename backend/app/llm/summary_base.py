"""Phase 9.8 — Policy Summary Generator 抽象（可插拔 Provider）。

与 Phase 8B AnswerGenerator、Phase 9.7 ClaimVerificationGenerator 相互独立：
- 输入：EvidencePool（multi-topic 证据池）
- 输出：独立 Schema（PolicySummaryResult），不复用/不修改 GroundedAnswer / ClaimVerificationResult

上层（SummaryPipeline / API）只依赖本抽象，切换 provider 不改调用方。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.evidence import EvidencePack
from app.schemas.summary import PolicySummaryResult


class SummaryGenerator(ABC):
    """把「多主题证据池」收敛成结构化保单体检结果。"""

    @abstractmethod
    def generate(self, policy_id: str, pack: EvidencePack) -> PolicySummaryResult:
        """基于证据池生成保单体检；不得臆造合同事实，禁止脑补 value。"""
        raise NotImplementedError

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider 名称。"""
        raise NotImplementedError

    @property
    def llm_call_count(self) -> int:
        return 0

    @property
    def structured_retry_count(self) -> int:
        return 0


class SummaryGenerationError(RuntimeError):
    """生成层受控错误：结构化输出校验失败且重试后仍无效。

    API 层捕获后返回 502，不暴露内部细节 / Key。
    """
