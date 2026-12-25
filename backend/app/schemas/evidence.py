"""Phase 8A — Evidence Pack 数据结构。

把 Phase 7B 的检索/重排结果（RerankedResult）收敛成稳定、可追溯、
适合后续 LLM 输入的 EvidencePack。

设计约束（来自 spec）：
- 每条证据都保留 provenance：policy_id / chunk_id / source_file / page_start / page_end
- Citation ID（E1/E2/...）按 rerank 顺序生成，deterministic
- 不在这里生成自然语言答案（答案由 Phase 8B 完成）
- 评分（retrieval_score / reranker_score）虽然可以保留在内部，但
  render_evidence_context 默认不输出给 LLM（不是合同事实）
"""

from pydantic import BaseModel, Field


class EvidenceItem(BaseModel):
    """单条证据，对应一条检索命中的 chunk（已通过去重/质量守卫）。

    evidence_id 形如 E1/E2/...，由 EvidenceBuilder 按 rerank 顺序分配，
    供后续 LLM 回答时做引用（"见证据 E1，合同第 6 页"）。
    """

    evidence_id: str = Field(description="Citation ID，按 rerank 顺序生成 E1/E2/...")
    chunk_id: str = Field(description="命中的分块 ID（provenance）")
    policy_id: str = Field(description="所属保单 ID（provenance / 数据隔离）")
    source_file: str = Field(default="", description="来源文件名（provenance）")
    page_start: int = Field(description="起始页码（provenance，从 1 开始）")
    page_end: int = Field(description="结束页码（跨页时 > page_start）")

    text: str = Field(description="证据文本（可能经过 overlap 裁切 / budget 截断）")

    retrieval_rank: int = Field(description="重排前的检索名次")
    rerank_rank: int = Field(description="重排后的名次，1 为最相关")

    # 文本统计 / 截断标记（provenance 不受影响，页码始终来自原始 chunk）
    character_count: int = Field(default=0, description="text 的字符数（截断后为准）")
    truncated: bool = Field(
        default=False,
        description="是否因 context budget 对单条证据做了截断",
    )

    def page_label(self) -> str:
        """给 LLM 上下文用的页码标签：单页 'page 6'，跨页 'pages 5-6'。

        provenance 不能被模型自行猜测——页码必须来自这里。
        """
        if self.page_start == self.page_end:
            return f"page {self.page_start}"
        return f"pages {self.page_start}-{self.page_end}"


class EvidencePack(BaseModel):
    """一组证据（已按 rerank 顺序、去重、过质量守卫、受 budget 约束）。"""

    policy_id: str = Field(description="保单 ID")
    query: str = Field(description="原始查询")
    evidence_count: int = Field(description="证据条数（= len(evidences)）")
    evidences: list[EvidenceItem] = Field(default_factory=list)

    # 统计信息（便于后续生成层与报告使用，不改变 schema 语义）
    context_character_count: int = Field(
        default=0, description="所有证据文本字符数之和（截断后）"
    )
    truncated_count: int = Field(default=0, description="被截断的证据条数")

    def model_post_init(self, __context) -> None:
        # evidence_count 与 evidences 始终保持一致
        if self.evidence_count != len(self.evidences):
            self.evidence_count = len(self.evidences)


class AnswerCitation(BaseModel):
    """回答中对某条证据的引用。

    page_start / page_end / chunk_id 一律由后端从 EvidencePack 程序映射，
    模型只负责给出 evidence_id；模型不得自行决定页码或 chunk。
    """

    evidence_id: str = Field(description="引用的证据 ID（须对应 EvidencePack 中的 E*）")
    page_start: int = Field(default=0, description="引用页码起点（来自 EvidenceItem）")
    page_end: int = Field(default=0, description="引用页码终点（来自 EvidenceItem）")
    chunk_id: str = Field(default="", description="命中的分块 ID（来自 EvidenceItem，provenance）")


class GroundedAnswer(BaseModel):
    """Phase 8B 占位：带引用的合同回答契约（本阶段只定义，不实现生成）。"""

    answer: str = Field(default="", description="面向用户的自然语言回答")
    citations: list[AnswerCitation] = Field(default_factory=list)
    insufficient_evidence: bool = Field(
        default=False,
        description="证据不足、无法给出确定回答时为 True（Phase 8B 使用）",
    )
