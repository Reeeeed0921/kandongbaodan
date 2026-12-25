"""原生文档解析层。

职责区分：
    parsers/  → PDF / 文档的原生文本解析（本模块）
    ocr/      → 后续扫描件 OCR 兜底（本阶段不实现）

本模块只读取 PDF 内嵌的文本层，不做任何 OCR、不做 LLM 处理。
"""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from app.schemas.document import PageText, ParsedDocument
from app.services.pdf_limits import check_page_count, PdfPageLimitError

# PDF 文件头魔数
PDF_MAGIC = b"%PDF-"

# 清洗用正则（预编译）
_RE_MULTI_SPACE = re.compile(r"[ \t\u3000]+")
_RE_MULTI_BLANK_LINE = re.compile(r"\n{3,}")


def is_pdf_file(path: Path) -> bool:
    """校验文件头是否为 %PDF-（不依赖扩展名与 Content-Type）。"""
    try:
        with path.open("rb") as handle:
            return handle.read(len(PDF_MAGIC)) == PDF_MAGIC
    except OSError:
        return False


def render_page_png(path: Path, page_number: int, dpi: int = 200) -> bytes:
    """把指定页码渲染为 PNG 图像字节，供 OCR 引擎识别。

    只负责栅格化，不负责 OCR 本身。DPI 由调用方从配置传入，不在此硬编码。

    Raises:
        ValueError: 文件不是有效 PDF、页码越界或渲染失败
    """
    if not is_pdf_file(path):
        raise ValueError("文件不是有效的 PDF（文件头不是 %PDF-）")

    try:
        with pymupdf.open(path) as document:
            check_page_count(document.page_count)
            if page_number < 1 or page_number > document.page_count:
                raise ValueError(
                    f"页码越界：{page_number}，文档共 {document.page_count} 页"
                )
            pixmap = document[page_number - 1].get_pixmap(dpi=dpi)
            return pixmap.tobytes("png")
    except ValueError:
        raise
    except Exception as exc:  # PyMuPDF 对损坏文件会抛各类异常
        raise ValueError(f"PDF 页面渲染失败：{exc}") from exc


def clean_text(text: str) -> str:
    """低风险文本清洗。

    只做：统一换行符、压缩行内多余空白、压缩连续空行、去除首尾空白。
    明确保留：金额、数字、标点、表格文字与原始措辞。
    """
    if not text:
        return ""

    # 统一换行符
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    # 全角空格 / 不换行空格 → 普通空格
    cleaned = cleaned.replace("\u00a0", " ").replace("\u3000", " ")
    # 行内连续空白压缩为单个空格
    cleaned = _RE_MULTI_SPACE.sub(" ", cleaned)
    # 连续空行压缩为最多一个空行
    cleaned = _RE_MULTI_BLANK_LINE.sub("\n\n", cleaned)
    # 去掉每行首尾空白，再去掉整体首尾空白
    cleaned = "\n".join(line.strip() for line in cleaned.split("\n"))

    return cleaned.strip()


def parse_pdf(
    path: Path,
    policy_id: str,
    min_characters: int,
    min_text_page_ratio: float,
) -> ParsedDocument:
    """解析 PDF 原生文本层。

    Args:
        path: PDF 文件路径
        policy_id: 保单 ID
        min_characters: 全文最少字符数阈值，低于该值判定需要 OCR
        min_text_page_ratio: 有文本页数占比阈值，低于该值判定需要 OCR

    Raises:
        ValueError: 文件不是有效 PDF 或无法解析
    """
    if not is_pdf_file(path):
        raise ValueError("文件不是有效的 PDF（文件头不是 %PDF-）")

    pages: list[PageText] = []

    try:
        with pymupdf.open(path) as document:
            check_page_count(document.page_count)
            for index, page in enumerate(document, start=1):
                raw_text = page.get_text("text") or ""
                text = clean_text(raw_text)
                pages.append(
                    PageText(
                        page_number=index,
                        text=text,
                        character_count=len(text),
                        has_text=bool(text),
                    )
                )
    except PdfPageLimitError:
        raise
    except Exception as exc:  # PyMuPDF 对损坏文件会抛各类异常
        raise ValueError(f"PDF 解析失败：{exc}") from exc

    page_count = len(pages)
    total_characters = sum(page.character_count for page in pages)
    text_page_count = sum(1 for page in pages if page.has_text)
    text_page_ratio = text_page_count / page_count if page_count else 0.0

    # 规则透明：字符总量不足，或绝大多数页面没有可提取文本 → 需要 OCR
    needs_ocr = (
        total_characters < min_characters or text_page_ratio < min_text_page_ratio
    )

    return ParsedDocument(
        policy_id=policy_id,
        source_file=path.name,
        page_count=page_count,
        total_characters=total_characters,
        needs_ocr=needs_ocr,
        pages=pages,
    )
