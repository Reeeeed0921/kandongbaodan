"""Check the PDF page tree before rendering, extracting text, or merging."""
import pymupdf
from app.config import settings


class PdfPageLimitError(ValueError):
    pass


def check_page_count(count):
    if count > settings.pdf_max_pages:
        raise PdfPageLimitError(f'每份保单最多支持 {settings.pdf_max_pages} 页，请拆分后上传')


def check_pdf_pages(path, *, allow_unreadable=False):
    try:
        with pymupdf.open(path) as document:
            count = document.page_count
            check_page_count(count)
            return count
    except PdfPageLimitError:
        raise
    except Exception:
        # Preserve the existing upload contract for incomplete/malformed files;
        # the parser rejects them before OCR. Readable PDFs are always checked.
        if not allow_unreadable:
            raise
        return None
