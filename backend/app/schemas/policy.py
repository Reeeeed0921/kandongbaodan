"""保单相关的请求/响应模型。"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.retrieval import RerankedResult, RetrievalResult

# 状态取值（后续再扩展 indexed / ready / failed）
STATUS_UPLOADED = "uploaded"
STATUS_PARSED = "parsed"
STATUS_NEEDS_OCR = "needs_ocr"
STATUS_CHUNKED = "chunked"
STATUS_INDEXED = "indexed"


class InsuredPersonInfo(BaseModel):
    """User-supplied filing label; never treated as contract/model evidence."""

    name: str = Field(min_length=1, max_length=50)
    relationship: str = Field(min_length=1, max_length=20)

    @field_validator("name", "relationship", mode="before")
    @classmethod
    def clean_label(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("姓名与关系不能包含换行或控制字符")
        return value


class PolicyUploadResponse(BaseModel):
    """上传成功后的返回结构。"""

    policy_id: str = Field(description="系统生成的唯一保单 ID（UUID4）")
    original_filename: str = Field(description="用户上传时的原始文件名")
    content_type: str = Field(description="上传时的 Content-Type")
    size_bytes: int = Field(description="文件字节数")
    status: str = Field(default=STATUS_UPLOADED, description="当前处理状态")
    insured_person: InsuredPersonInfo | None = None
    payment_required: bool = True


class PolicyBatchUploadResponse(PolicyUploadResponse):
    """Multiple ordered attachments merged into one policy PDF."""

    attachment_count: int = Field(ge=1, le=9)


class PolicyParseResponse(BaseModel):
    """解析完成后的返回结构。

    扫描件同样返回解析成功（status=parsed），仅以 needs_ocr=true 标记需要 OCR 兜底。
    """

    policy_id: str = Field(description="保单 ID")
    status: str = Field(default=STATUS_PARSED, description="当前处理状态")
    page_count: int = Field(ge=0, description="总页数")
    total_characters: int = Field(ge=0, description="全文字符数合计")
    needs_ocr: bool = Field(description="原生文本不足，是否需要 OCR")


class PolicyChunkResponse(BaseModel):
    """分块完成后的返回结构。

    分块只依赖 parsed.json（只读），因此本接口不会改变解析结果。
    """

    policy_id: str = Field(description="保单 ID")
    status: str = Field(default=STATUS_CHUNKED, description="当前处理状态")
    chunk_count: int = Field(ge=0, description="分块数量")
    chunk_size: int = Field(ge=1, description="本次使用的 chunk_size")
    chunk_overlap: int = Field(ge=0, description="本次使用的 chunk_overlap")
    total_characters: int = Field(ge=0, description="所有 chunk 的字符数合计（含 overlap 重复部分）")


class PolicyStatusResponse(BaseModel):
    """查询保单状态的返回结构。

    当前可能取值：
        uploaded   已上传，尚未解析
        parsed     已解析，原生文本充足
        needs_ocr  已解析，原生文本不足，需要 OCR 兜底

    状态体系后续再扩展：parsing → indexed → ready / failed
    """

    policy_id: str = Field(description="保单 ID")
    status: str = Field(description="当前处理状态")
    payment_required: bool = True


class PolicyIndexResponse(BaseModel):
    """索引完成后的返回结构。

    索引成功则 status=indexed；失败应由调用方返回正确 HTTP 错误，保持 chunked 状态，
    不要伪装成功。
    """

    policy_id: str = Field(description="保单 ID")
    indexed_chunks: int = Field(ge=0, description="成功写入向量库的 chunk 数量")
    status: str = Field(default=STATUS_INDEXED, description="当前处理状态")


class SearchRequest(BaseModel):
    """检索请求体。

    mode 扩展于 Phase 7A/7B：dense / sparse / hybrid / hybrid_rerank。
    默认 "dense" 以保持 Phase 6 API 向后兼容（不支持 sparse/hybrid 的客户端不传即可）。
    """

    query: str = Field(description="用户自然语言能力查询")
    top_k: int | None = Field(
        default=None, ge=1, le=50, description="返回条数（缺省用配置默认值）"
    )
    mode: Literal["dense", "sparse", "hybrid", "hybrid_rerank"] = Field(
        default="dense",
        description=(
            "检索模式：dense=纯向量；sparse=纯词权；hybrid=两路 RRF 融合；"
            "hybrid_rerank=hybrid Top10 + Cross-Encoder Reranker 重排到 TopK"
        ),
    )


class PolicySearchResponse(BaseModel):
    """检索完成后的返回结构（dense / sparse / hybrid 模式）。"""

    policy_id: str = Field(description="保单 ID（检索隔离范围）")
    query: str = Field(description="原始查询")
    top_k: int = Field(description="实际使用的 top_k")
    results: list[RetrievalResult] = Field(description="按相似度降序的检索结果")


class PolicyRerankResponse(BaseModel):
    """重排检索完成后的返回结构（hybrid_rerank 模式）。

    同时保留重排前（retrieval_*）与重排后（reranker_*）信号，便于前端展示「为什么这条被提前」。
    """

    policy_id: str = Field(description="保单 ID（检索隔离范围）")
    query: str = Field(description="原始查询")
    top_k: int = Field(description="实际使用的 top_k（rerank 后）")
    candidate_k: int = Field(description="进入 reranker 的候选数量")
    reranker: str = Field(description="实际使用的 reranker provider 名称")
    results: list[RerankedResult] = Field(description="按 reranker_score 降序的重排结果")
