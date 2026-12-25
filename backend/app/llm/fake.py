"""Phase 8B — Fake Answer Generator（确定性桩，不联网、不加载模型）。

用于默认 pytest 与本地演示：给定证据包，返回确定性、可复现的 GroundedAnswer，
不依赖任何外部 LLM / API Key。上层调用方代码路径与真实 provider 完全一致。
"""

from __future__ import annotations

from app.llm.base import AnswerGenerator
from app.schemas.evidence import AnswerCitation, EvidencePack, GroundedAnswer


class FakeAnswerGenerator(AnswerGenerator):
    """确定性桩：引用全部证据，不臆造；无证据时标记不足。"""

    def __init__(self, model: str = "fake", base_url: str = "fake", api_key: str = "fake") -> None:
        self._model = model
        # 桩不调用任何外部服务，调用计数恒为 0
        self.llm_call_count = 0
        self.last_prompt_tokens = 0
        self.last_completion_tokens = 0
        self.last_latency_s = 0.0

    @property
    def name(self) -> str:
        return "fake"

    def generate(self, query: str, pack: EvidencePack) -> GroundedAnswer:
        if not pack.evidences:
            return GroundedAnswer(
                answer="（无可用证据，无法回答）",
                citations=[],
                insufficient_evidence=True,
            )

        ids = "、".join(ev.evidence_id for ev in pack.evidences)
        answer = (
            f"根据保单条款（证据 {ids}），关于「{query}」的相关约定如下，"
            f"详见各证据来源页码。"
        )
        citations = [
            AnswerCitation(
                evidence_id=ev.evidence_id,
                page_start=ev.page_start,
                page_end=ev.page_end,
                chunk_id=ev.chunk_id,
            )
            for ev in pack.evidences
        ]
        return GroundedAnswer(
            answer=answer,
            citations=citations,
            insufficient_evidence=False,
        )
