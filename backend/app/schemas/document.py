"""解析后的文档数据结构。

parsed.json 的结构定义在此。页码从 1 开始并全程保留，
这是后续 RAG 引用「依据合同第 N 页」的基础。
"""

from pydantic import BaseModel, Field


class PageText(BaseModel):
    """单页文本。"""

    page_number: int = Field(ge=1, description="页码，从 1 开始")
    text: str = Field(description="清洗后的页面文本")
    character_count: int = Field(ge=0, description="该页字符数")
    has_text: bool = Field(description="该页是否提取到文本")
    is_blank: bool = Field(default=False, description="原PDF经检查确认的空白页，保留页码")


class ParsedDocument(BaseModel):
    """整份文档的解析结果。"""

    policy_id: str = Field(description="保单 ID")
    source_file: str = Field(default="original.pdf", description="来源文件名")
    page_count: int = Field(ge=0, description="总页数")
    total_characters: int = Field(ge=0, description="全文字符数合计")
    needs_ocr: bool = Field(description="原生文本不足，是否需要 OCR 兜底")
    pages: list[PageText] = Field(default_factory=list, description="逐页文本")
