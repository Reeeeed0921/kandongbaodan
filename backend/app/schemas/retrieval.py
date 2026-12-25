"""检索结果（RetrievalResult）数据结构。"""

from pydantic import BaseModel, Field


class RetrievalResult(BaseModel):
    """单条检索命中结果。

    score 的语义由向量库度量决定：本项目使用 Milvus COSINE 度量，
    返回值为余弦相似度，**score 越高越相似**（范围约 [-1, 1]）。
    rank 由高到低排序，1 表示最相似。
    """

    chunk_id: str = Field(description="命中的分块 ID")
    policy_id: str = Field(description="所属保单 ID（用于数据隔离校验）")
    text: str = Field(default="", description="分块文本")
    page_start: int = Field(default=0, description="起始页码")
    page_end: int = Field(default=0, description="结束页码")
    score: float = Field(description="相似度分数（COSINE：越高越相似）")
    rank: int = Field(description="排序名次，1 为最相似")
    source_file: str = Field(default="", description="来源文件名")


class RerankedResult(BaseModel):
    """经过 Cross-Encoder Reranker 重排后的结果。

    同时保留「重排前」的检索信号（retrieval_score / retrieval_rank）与
    「重排后」的信号（reranker_score / rerank_rank），便于在报告里观察：
        before: rank 7
        after:  rank 1
    """

    chunk_id: str = Field(description="命中的分块 ID")
    policy_id: str = Field(description="所属保单 ID（用于数据隔离校验）")
    text: str = Field(default="", description="分块文本")
    page_start: int = Field(default=0, description="起始页码")
    page_end: int = Field(default=0, description="结束页码")
    source_file: str = Field(default="", description="来源文件名")

    # 重排前的检索信号（来自 HybridRetriever）
    retrieval_score: float = Field(description="重排前相似度分数（COSINE：越高越相似）")
    retrieval_rank: int = Field(description="重排前的排序名次")

    # 重排后的信号（来自 Reranker provider）
    reranker_score: float = Field(description="Cross-Encoder 相关性分数（越高越相关）")
    rerank_rank: int = Field(description="重排后的排序名次，1 为最相关")
