"""Render an original PDF page without reconstructing its table/text layout."""
from pathlib import Path
import pymupdf


class PageImageError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail


def visual_clip(page) -> pymupdf.Rect:
    # Focus is a whitespace-only crop, never a relevance/meaning crop.
    from app.services.pdf_layout import content_clip
    return content_clip(page)


def render_original_page(path: Path, page_number: int, *, focus_visual: bool=False, table_index: int | None=None) -> bytes:
    try:
        with pymupdf.open(path) as document:
            if document.needs_pass:
                raise PageImageError(422, '此PDF需要密码，暂时无法展示原版页面')
            if not 1 <= page_number <= document.page_count:
                raise PageImageError(404, '合同中没有这一页')
            page = document[page_number-1]
            if page.rect.width <= 0 or page.rect.height <= 0:
                raise PageImageError(422, '这一页无法展示，请打开原始PDF核对')
            # Bound output size while retaining the complete page and rotation.
            if table_index is not None:
                from app.services.table_projection import table_pages
                projection=table_pages(path).get(page_number)
                if projection is None or not 0<=table_index<len(projection.regions):
                    raise PageImageError(404,'这一页没有对应的原文表格')
                clip=pymupdf.Rect(projection.regions[table_index])
            else:
                clip=visual_clip(page) if focus_visual else page.rect
            scale = min(3.0 if focus_visual or table_index is not None else 2.5, 2200/max(clip.width,clip.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),
                clip=clip, colorspace=pymupdf.csRGB, alpha=False).tobytes('png')
    except PageImageError:
        raise
    except (OSError,ValueError,RuntimeError):
        raise PageImageError(422, '原版页面暂时无法展示，请打开原始PDF核对') from None
