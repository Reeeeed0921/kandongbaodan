"""Phase 8C — /ask 接口数据结构。

- AskRequest：/ask 请求体（前端只需提供 query）
- PolicyAskResponse：/ask 响应（面向用户的带引用回答 + 引用溯源）

统一产品接口为 POST /api/v1/policies/{policy_id}/ask；
GroundedAnswer / AnswerCitation 定义在 schemas/evidence.py。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.evidence import AnswerCitation, GroundedAnswer
from app.schemas.source_display import CitationSourceDisplay


class DisplayAnswerCitation(AnswerCitation, CitationSourceDisplay):
    """API display fields; internal generation/provenance remains unchanged."""


class AskRequest(BaseModel):
    """/ask 请求体：前端只需提供自然语言问题。

    注意：前端不提供 chunks / evidence / scores / model / prompt——
    这些全部由后端 RAGPipeline 内部生成（检索 → 重排 → 证据 → 生成）。
    """

    query: str = Field(description="用户自然语言问题")


class PolicyAskResponse(BaseModel):
    """/ask 响应：带引用的合同回答 + 引用溯源。"""

    policy_id: str
    query: str
    answer: str
    insufficient_evidence: bool = Field(
        description="证据不足、无法给出确定回答时为 True"
    )
    citations: list[DisplayAnswerCitation] = Field(
        description="引用列表；每条含 evidence_id / page_start / page_end / chunk_id（均来自 EvidencePack，后端程序映射）"
    )

    @classmethod
    def from_grounded(
        cls,
        policy_id: str,
        query: str,
        grounded: GroundedAnswer,
    ) -> "PolicyAskResponse":
        return cls(
            policy_id=policy_id,
            query=query,
            answer=grounded.answer,
            insufficient_evidence=grounded.insufficient_evidence,
            citations=[DisplayAnswerCitation.model_validate(c.model_dump()) for c in grounded.citations],
        )
