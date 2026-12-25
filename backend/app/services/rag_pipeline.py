"""Phase 8C — RAG Pipeline（端到端编排层）。

职责（来自 spec）：
    ask(policy_id, query) -> GroundedAnswer
内部严格按：
    RetrievalPipeline（候选检索 + Reranker）
        → EvidenceBuilder（去重 / 质量守卫 / budget / citation ID）
        → AnswerGenerator（可插拔，只依赖抽象）
RAGPipeline 只依赖抽象接口：RetrievalPipeline / EvidenceBuilder / AnswerGenerator。
API route 不写任何 Milvus search / reranker / DeepSeek client / prompt。

空证据（EvidencePack.evidence_count == 0）→ 不调用 LLM，直接返回
insufficient_evidence=True（item 6：LLM call count = 0）。
"""

from __future__ import annotations

from typing import Optional
import re

from app.evidence.builder import EvidenceBuilder, build_evidence_pack
from app.llm.base import AnswerGenerator
from app.llm.factory import build_answer_generator
from app.retrieval.retriever import Retriever
from app.schemas.evidence import EvidencePack, GroundedAnswer
from app.services.retrieval_pipeline import RetrievalPipeline, build_retrieval_pipeline
from app.services.qa_topic_hints import cached_topic_hints
from app.services.summary_grounding import is_directory_only


class RAGPipeline:
    """端到端 RAG 编排：检索 → 重排 → 证据 → 生成。"""

    def __init__(
        self,
        retrieval: RetrievalPipeline,
        builder: Optional[EvidenceBuilder] = None,
        generator: Optional[AnswerGenerator] = None,
    ) -> None:
        self._retrieval = retrieval
        self._builder = builder or EvidenceBuilder()
        # generator 缺省由 factory 决定（settings.llm_provider → deepseek/fake）
        self._generator = generator or build_answer_generator()
        # 便于 API 层构造响应 / 报告：保留最近一次 pack
        self.last_pack: EvidencePack | None = None

    @property
    def generator_name(self) -> str:
        return self._generator.name

    @property
    def llm_call_count(self) -> int:
        return getattr(self._generator, "llm_call_count", 0)

    def ask(
        self,
        policy_id: str,
        query: str,
        mode: str = "hybrid",
        top_k: Optional[int] = None,
    ) -> GroundedAnswer:
        # 1) Phase 7B：hybrid 检索 → TopN 候选 → Reranker → Final TopK
        reranked = self._retrieval.retrieve_reranked(
            policy_id, query, mode=mode, top_k=top_k
        )
        # A compound question about actual premium/pay term and this contract's
        # coverage period needs evidence for both concepts. A single semantic
        # ranking can otherwise retain only the duration of *waived contracts*.
        topics = [
            (key,topic) for pattern, key,topic in (
                (r'保费|保险费|交多少钱|交多少年|交费期间|缴费期限|交费期限|缴费期间', 'payment','保险费的支付 交费方式 交费期间'),
                (r'保险期间|保障期间|合同有效期|保险期限|到哪天', 'period','保险期间 合同有效期'),
            ) if re.search(pattern, query)
        ]
        if len(topics) > 1:
            required = []
            hints=cached_topic_hints(policy_id)
            for key,topic in topics:
                if key in hints:
                    required.extend(hints[key])
                else:
                    candidates=self._retrieval.retrieve_reranked(policy_id, topic, mode=mode, top_k=3)
                    required.extend([r for r in candidates if not is_directory_only(r.text)][:1])
            # Reassign ranks, never source IDs/pages/text. The existing builder
            # still enforces ownership, deduplication and context budgets.
            reranked = [item.model_copy(update={'rerank_rank': i+1})
                for i,item in enumerate([*required,*reranked])]
        # 2) Phase 8A：收敛成可追溯 EvidencePack
        pack = build_evidence_pack(policy_id, query, reranked)
        self.last_pack = pack
        # 3) 空证据 → 跳过 LLM（item 6）
        if not pack.evidences:
            return GroundedAnswer(answer="", citations=[], insufficient_evidence=True)
        # 4) Phase 8B/8C：可插拔 AnswerGenerator 产出带引用回答
        return self._generator.generate(query, pack)


def build_rag_pipeline(
    retrieval: Optional[RetrievalPipeline] = None,
    generator: Optional[AnswerGenerator] = None,
    builder: Optional[EvidenceBuilder] = None,
) -> RAGPipeline:
    """构造 RAGPipeline（依赖可注入，便于测试替换 fake）。

    默认：真实 RetrievalPipeline + 由 config.llm_provider 决定的生成器。
    """
    if retrieval is None:
        # build_retrieval_pipeline 内部构建 HybridRetriever + Reranker
        retrieval = build_retrieval_pipeline()
    return RAGPipeline(retrieval=retrieval, generator=generator, builder=builder)
