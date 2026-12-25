"""Phase 9.7 — Claim Verification Pipeline（端到端编排）。

严格复用现有架构，不为 verify-claim 复制一套 retrieval：

    claim
      → RetrievalPipeline.retrieve_reranked（Hybrid 检索 + SiliconFlow Reranker）
      → EvidenceBuilder（去重 / 质量守卫 / budget / E1..En）
      → ClaimVerificationGenerator（独立 Schema，不污染 GroundedAnswer）
      → 后端 verdict 一致性校验 + citation 安全映射

API route 只做：接收 → 调本 pipeline → 组装响应。
"""

from __future__ import annotations

from typing import Optional

from app.evidence.builder import EvidenceBuilder, build_evidence_pack
from app.llm.claim_base import ClaimVerificationGenerator
from app.llm.claim_deepseek import DeepSeekClaimVerificationGenerator
from app.schemas.claim import ClaimVerificationResult
from app.schemas.evidence import EvidencePack
from app.services.retrieval_pipeline import RetrievalPipeline, build_retrieval_pipeline


class ClaimVerificationPipeline:
    """销售说法核查编排：检索 → 重排 → 证据 → 核查生成。"""

    def __init__(
        self,
        retrieval: RetrievalPipeline,
        builder: Optional[EvidenceBuilder] = None,
        generator: Optional[ClaimVerificationGenerator] = None,
    ) -> None:
        self._retrieval = retrieval
        self._builder = builder or EvidenceBuilder()
        self._generator = generator or DeepSeekClaimVerificationGenerator()
        self.last_pack: EvidencePack | None = None

    @property
    def generator_name(self) -> str:
        return self._generator.name

    @property
    def llm_call_count(self) -> int:
        return self._generator.llm_call_count

    @property
    def structured_retry_count(self) -> int:
        return self._generator.structured_retry_count

    def verify_claim(
        self,
        policy_id: str,
        claim: str,
        mode: str = "hybrid",
        top_k: Optional[int] = None,
    ) -> ClaimVerificationResult:
        """核查一条销售说法。claim 本身即检索 query（找相关合同条款）。"""
        reranked = self._retrieval.retrieve_reranked(
            policy_id, claim, mode=mode, top_k=top_k
        )
        pack = build_evidence_pack(policy_id, claim, reranked)
        self.last_pack = pack
        return self._generator.verify(claim, pack)


def build_claim_verification_pipeline(
    retrieval: Optional[RetrievalPipeline] = None,
    generator: Optional[ClaimVerificationGenerator] = None,
    builder: Optional[EvidenceBuilder] = None,
) -> ClaimVerificationPipeline:
    """构造 pipeline（依赖可注入，测试替换为 fake）。"""
    if retrieval is None:
        retrieval = build_retrieval_pipeline()
    return ClaimVerificationPipeline(
        retrieval=retrieval, generator=generator, builder=builder
    )
