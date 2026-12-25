"""分块（chunk）数据结构。

chunks.json 的结构定义在此。每个 chunk 都保留来源页码区间
（page_start / page_end），这是后续检索阶段回答「依据合同第 N 页」的基础。

本阶段只做 deterministic character-based chunking，
不涉及 Embedding / Vector DB / Retrieval / RAG。
"""

from pydantic import BaseModel, Field


class DocumentChunk(BaseModel):
    """单个文本块。"""

    chunk_id: str = Field(description="稳定唯一的分块 ID（同一输入多次运行结果一致）")
    text: str = Field(description="分块文本")
    character_count: int = Field(ge=0, description="分块字符数")
    page_start: int = Field(ge=1, description="起始页码，从 1 开始")
    page_end: int = Field(ge=1, description="结束页码，从 1 开始（跨页时 > page_start）")


class ChunkedDocument(BaseModel):
    """整份文档的分块结果。"""

    policy_id: str = Field(description="保单 ID")
    source_file: str = Field(default="original.pdf", description="来源文件名（沿用 ParsedDocument）")
    chunk_count: int = Field(ge=0, description="分块数量")
    chunk_size: int = Field(ge=1, description="本次实际使用的 chunk_size")
    chunk_overlap: int = Field(ge=0, description="本次实际使用的 chunk_overlap")
    chunks: list[DocumentChunk] = Field(default_factory=list, description="按文档顺序排列的分块")
