"""Conservative original-layout display decisions from the owned PDF itself.

Layout is presentation metadata, not extracted financial facts. It is computed
for older uploads too and never changes parsed text, summaries or citations.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import pymupdf


@dataclass(frozen=True)
class PageLayout:
    kind: str

    @property
    def original_layout(self) -> bool:
        return self.kind != 'text'


def confirmed_blank_page(page) -> bool:
    # Never call an unreadable image/table blank. Require an empty native
    # content layer, no drawing/image/annotation, and a pure-white rendering.
    if page.get_text().strip() or page.get_images() or page.get_drawings() or page.first_annot:
        return False
    scale = min(1, 1200/max(page.rect.width,page.rect.height))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),colorspace=pymupdf.csGRAY,alpha=False)
    return bool(pix.samples) and min(pix.samples) == 255


def _aligned_numeric_rows(page) -> bool:
    # Borderless tables often have no PDF grid paths. Repeated numeric cells
    # in at least three separated columns are enough to retain native layout.
    rows = []
    for word in sorted(page.get_text('words'), key=lambda w: (w[1], w[0])):
        center = (word[1] + word[3]) / 2
        row = next((r for r in rows if abs(r[0] - center) < 3), None)
        if row is None:
            rows.append([center, [word]])
        else:
            row[1].append(word)
    candidate_rows = []
    for _, words in rows:
        cells = []
        for word in sorted(words, key=lambda w: w[0]):
            if cells and word[0] - cells[-1][1] < 8:
                cells[-1][1] = word[2]
                cells[-1][2] += word[4]
            else:
                cells.append([word[0], word[2], word[4]])
        numeric = [c for c in cells if re.fullmatch(r'[\d.,%％/xX+≥≤<>～~—\-]+', c[2])]
        if len(cells) >= 3 and len(numeric) >= 2:
            candidate_rows.append(cells)
    for i, first in enumerate(candidate_rows):
        for second in candidate_rows[i+1:]:
            matches = sum(any(abs(a[0]-b[0]) < 7 for b in second) for a in first)
            if matches >= 3:
                return True
    # A two-row benefits table may have only one numeric row. Its repeated
    # separated header/amount cells still must not be flattened into prose.
    text = ''.join(page.get_text().split())
    return bool(candidate_rows and re.search(
        r'给付比例|交费期间|缴费期间|保障计划|保险计划|赔偿比例|现金价值|保单年度|单位[：:]|\bT\b', text))


def inspect_page_layout(page) -> PageLayout:
    if confirmed_blank_page(page):
        return PageLayout('blank')
    for block in page.get_text('dict')['blocks']:
        if block.get('type') == 1:
            area = pymupdf.Rect(block['bbox']).get_area()
            if area >= page.rect.get_area() * .12:
                return PageLayout('image')
    # Inspect native drawing geometry only. General table-extraction engines
    # pull numeric/BLAS runtimes into the OCR/RAG server and can conflict with
    # its loaded models on Windows. Display does not need cell reconstruction.
    drawings = page.get_drawings()
    horizontal = set(); vertical = set()
    for drawing in drawings:
        for item in drawing['items']:
            if item[0] == 'l':
                a,b = item[1:3]
                if abs(a.y-b.y) < 1 and abs(a.x-b.x) > 30:
                    horizontal.add(round((a.y+b.y)/2))
                elif abs(a.x-b.x) < 1 and abs(a.y-b.y) > 8:
                    vertical.add(round((a.x+b.x)/2))
            elif item[0] == 're':
                rect = item[1]
                if rect.width > 30 and rect.height > 2:
                    horizontal.update((round(rect.y0),round(rect.y1)))
                    vertical.update((round(rect.x0),round(rect.x1)))
    if len(horizontal) >= 3 and len(vertical) >= 2:
        return PageLayout('table')
    if _aligned_numeric_rows(page):
        return PageLayout('table')
    # Many drawing paths or column layouts can also be unsafe as plain text.
    if len(drawings) >= 12:
        return PageLayout('complex')
    return PageLayout('text')


@lru_cache(maxsize=32)
def _cached_layout(path: str, mtime_ns: int, size: int) -> tuple[PageLayout, ...]:
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            return ()
        return tuple(inspect_page_layout(page) for page in doc)


def get_pdf_layout(path: Path) -> dict[int, PageLayout]:
    try:
        path = path.resolve()
        stat = path.stat()
        return dict(enumerate(_cached_layout(str(path), stat.st_mtime_ns, stat.st_size), 1))
    except (OSError, ValueError, RuntimeError):
        return {}


def apply_source_layout(citation, layouts: dict[int, PageLayout]) -> None:
    for passage in [*citation.source_passages, *citation.source_context]:
        kinds = {layouts[n].kind for n in range(passage.page_start, passage.page_end+1) if n in layouts}
        passage.original_layout = any(kind != 'text' for kind in kinds)
        passage.layout_kind = next((k for k in ('table', 'image', 'complex', 'unknown') if k in kinds), 'text')


def content_clip(page) -> pymupdf.Rect:
    """Remove outer whitespace only; never guess which source facts matter.

    A detected table does not authorize dropping nearby prose, plan labels or
    notes. Keep every visible body line, image and drawing. Only an isolated
    page counter at the extreme footer may be left outside the preview. The
    complete PDF page remains available in the original-document viewer.
    """
    if page.rotation:
        return page.rect
    boxes = []
    text_lines = [(pymupdf.Rect(line['bbox']), ''.join(s['text'] for s in line['spans']).strip())
                  for b in page.get_text('dict')['blocks'] for line in b.get('lines', [])]
    for block in page.get_text('dict')['blocks']:
        if block.get('type') == 1:
            boxes.append(pymupdf.Rect(block['bbox']))
        for line in block.get('lines', []):
            text = ''.join(span['text'] for span in line['spans']).strip()
            rect = pymupdf.Rect(line['bbox'])
            if not text:
                continue
            # A lone centered physical page counter, not a last numeric table
            # cell. Other footer text/conditions stay inside the native image.
            if (rect.y0 > page.rect.height * .90
                and page.rect.width * .4 < (rect.x0+rect.x1)/2 < page.rect.width * .6
                and text == str(page.number+1)
                and all(r.y1 < rect.y0-40 or r == rect for r,t in text_lines if t)):
                continue
            boxes.append(rect)
    # A horizontal/vertical rule has an empty Rect in MuPDF's union semantics.
    # Inflate by its stroke before union or the outer table borders disappear.
    for drawing in page.get_drawings():
        rect = drawing['rect']
        if rect.width > 1 or rect.height > 1:
            margin = max(.6, float(drawing.get('width') or 0) / 2)
            boxes.append(rect + (-margin, -margin, margin, margin))
    if not boxes:
        return page.rect
    crop = pymupdf.Rect(boxes[0])
    for box in boxes[1:]:
        crop |= box
    crop = (crop + (-5, -5, 5, 5)) & page.rect
    return crop if crop.width > 0 and crop.height > 0 else page.rect
