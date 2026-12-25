"""文档解析服务（OCR 兜底编排）。

职责：
    读取 data/uploads/<policy_id>/original.pdf
        → 调用 app/parsers/pdf_parser 提取原生文本
        → 若部分页面缺原生文本，调用 OCR 引擎（app/ocr）补齐
        → 合并原生 + OCR 结果，统一为 ParsedDocument
        → 写入 data/parsed/<policy_id>/parsed.json

OCR 是 fallback，不替代原生解析；优先使用 PDF 自带文字。
OCR 引擎通过依赖注入传入，未传入（或引擎不可用）时回退为纯原生文本层。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.config import settings
from app.ocr.ocr_engine import OcrEngine
from app.parsers.pdf_parser import clean_text, parse_pdf, render_page_png
from app.schemas.document import ParsedDocument
from app.services.policy_storage import ORIGINAL_FILENAME
from app.services.pdf_limits import PdfPageLimitError

PARSED_FILENAME = "parsed.json"


class DocumentParseError(Exception):
    """解析层业务异常，携带建议的 HTTP 状态码与错误说明。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class DocumentParserService:
    """保单文档解析服务。

    uploads_dir / parsed_dir 可注入，便于测试使用临时目录。
    ocr_engine 可注入；为 None 时跳过 OCR，仅使用原生文本层。
    """

    def __init__(
        self,
        uploads_dir: Path | None = None,
        parsed_dir: Path | None = None,
        ocr_engine: OcrEngine | None = None,
    ) -> None:
        self.uploads_dir = (
            Path(uploads_dir) if uploads_dir is not None else settings.uploads_dir
        )
        self.parsed_dir = (
            Path(parsed_dir) if parsed_dir is not None else settings.parsed_dir
        )
        self.ocr_engine = ocr_engine

    def source_path(self, policy_id: str) -> Path:
        """原始 PDF 路径。"""
        return self.uploads_dir / policy_id / ORIGINAL_FILENAME

    def parsed_path(self, policy_id: str) -> Path:
        """解析结果 JSON 路径（不保证存在）。"""
        return self.parsed_dir / policy_id / PARSED_FILENAME

    def is_parsed(self, policy_id: str) -> bool:
        """是否已完成解析。"""
        return self.parsed_path(policy_id).is_file()

    def load_parsed(self, policy_id: str) -> ParsedDocument | None:
        """读取已保存的解析结果，不存在返回 None。"""
        path = self.parsed_path(policy_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DocumentParseError(500, f"解析结果读取失败：{exc}") from exc
        return ParsedDocument(**data)

    def parse_policy(self, policy_id: str) -> ParsedDocument:
        """解析指定保单的 PDF，并持久化 parsed.json。

        流程：原生解析 → （若部分页面缺原生文本且注入了 OCR 引擎）OCR 兜底
        → 合并 → 重算字符数与 needs_ocr → 原子写盘。
        """
        source = self.source_path(policy_id)

        if not source.is_file():
            raise DocumentParseError(404, f"保单不存在：{policy_id}")

        try:
            document = parse_pdf(
                source,
                policy_id=policy_id,
                min_characters=settings.pdf_min_text_characters,
                min_text_page_ratio=settings.pdf_min_text_page_ratio,
            )
        except PdfPageLimitError as exc:
            raise DocumentParseError(413, str(exc)) from exc
        except ValueError as exc:
            # PDF 损坏、文件头不合法、PyMuPDF 解析失败
            raise DocumentParseError(400, str(exc)) from exc
        except Exception as exc:  # 兜底，避免未捕获异常造成 500 无信息
            raise DocumentParseError(500, f"文档解析失败：{exc}") from exc

        # OCR 兜底：仅在注入了引擎、且存在缺原生文本的页面时触发。
        # 完全原生文本 PDF（每个页面都有字）不会调用 OCR。
        if self.ocr_engine is not None and any(
            not page.has_text for page in document.pages
        ):
            document = self._apply_ocr(document, source)

        # Official contracts may contain deliberate separator pages. OCR
        # returning nothing there is not missing policy information. Confirm
        # against the actual PDF pixels, never infer blankness from OCR alone.
        self._confirm_empty_pages(document, source)

        self._write_parsed(policy_id, document)
        return document

    def _confirm_empty_pages(self, document: ParsedDocument, source: Path) -> None:
        missing = [p for p in document.pages if not p.has_text and not p.text.strip()]
        if not missing:
            return
        import pymupdf
        from app.services.pdf_layout import confirmed_blank_page
        try:
            with pymupdf.open(source) as pdf:
                for page in missing:
                    if 1 <= page.page_number <= len(pdf):
                        page.is_blank = confirmed_blank_page(pdf[page.page_number-1])
        except (OSError,ValueError,RuntimeError):
            return
        if any(p.is_blank for p in missing):
            document.needs_ocr = (document.total_characters < settings.pdf_min_text_characters or
                any(not p.has_text and not p.is_blank for p in document.pages))

    def _apply_ocr(self, document: ParsedDocument, source: Path) -> ParsedDocument:
        """对缺原生文本的页面逐页 OCR，并用结果替换原页文本。

        只处理 has_text 为 False 的页面（其余保持原生文本）。
        单页 OCR 异常时降级：保留该页为空，不中断整份解析。
        完成后重算 total_characters 与 needs_ocr，统一输出结构。
        """
        for page in document.pages:
            if page.has_text:
                continue

            try:
                png_bytes = render_page_png(
                    source, page.page_number, dpi=settings.ocr_dpi
                )
                raw_text = self.ocr_engine.recognize(png_bytes)
            except Exception:
                # OCR 失败：该页保持空文本，整体 needs_ocr 仍可能为 True
                continue

            text = clean_text(raw_text)
            page.text = text
            page.character_count = len(text)
            page.has_text = bool(text)

        # 重算全文字符数（供响应与落盘使用）
        document.total_characters = sum(p.character_count for p in document.pages)

        # OCR 兜底已完成：needs_ocr 不再沿用原生阶段的字符/页数阈值，
        # 而是反映「是否仍有读不出的页面」。只要任意一页依旧缺文本
        # （OCR 失败、空结果或降级），就标记为 needs_ocr，交由上层决定后续；
        # 所有页面都已取得文本（无论长短）则视为解析完成，needs_ocr=False。
        document.needs_ocr = any(not p.has_text for p in document.pages)
        return document

    def _write_parsed(self, policy_id: str, document: ParsedDocument) -> None:
        """写入 parsed.json。

        先写临时文件再原子替换，避免中途失败留下半截 JSON。
        """
        target_dir = self.parsed_dir / policy_id
        target_dir.mkdir(parents=True, exist_ok=True)

        target = target_dir / PARSED_FILENAME
        tmp = target.with_name(f"{PARSED_FILENAME}.tmp")

        payload = json.dumps(
            document.model_dump(), ensure_ascii=False, indent=2
        )
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(target)
