"""Project ask/claim citations from current, owned source chunks, without LLMs.

History is never rewritten. Literal overlap can locate an answer's cited clause;
when wording is paraphrased, expand the whole retrieval source with an explicit
uncertainty label instead of pretending to know a narrower original quotation.
"""
from difflib import SequenceMatcher
from pathlib import Path
import re

from app.schemas.chunk import ChunkedDocument
from app.schemas.document import ParsedDocument
from app.schemas.summary import SummaryCitation
from app.services.evidence_display import _Source, _compact


_MARKERS = re.compile(r'\[\s*E\d+(?:\s*[,，、]\s*E\d+)*\s*\]|\bE\d+\b', re.I)


def _literal_anchors(answer: str, evidence_id: str, chunk_text: str) -> str:
    positions = [i for i, c in enumerate(chunk_text) if not c.isspace()]
    compact = _compact(chunk_text)
    previous_end = 0
    previous_context = ''
    anchors = []
    for marker in _MARKERS.finditer(answer):
        context = answer[previous_end:marker.start()]
        if not context.strip():
            context = previous_context
        else:
            context = re.sub(r'[。！？；;\s]+$','',context)
            context = re.split(r'[。！？；;\n]', context)[-1]
        previous_context = context
        previous_end = marker.end()
        if evidence_id.upper() not in {s.upper() for s in re.findall(r'E\d+', marker.group(),re.I)}:
            continue
        for block in SequenceMatcher(None, _compact(context), compact, autojunk=False).get_matching_blocks():
            if block.size < 16:
                continue
            original = chunk_text[positions[block.b]:positions[block.b+block.size-1]+1]
            if len(re.findall(r'[\u4e00-\u9fff]',original)) >= 6 and original not in anchors:
                anchors.append(original)
    return '\n\n'.join(anchors)


def enrich_exchange_evidence(response, parsed_dir: Path, source_pdf: Path | None = None):
    """Add source display to a detached public ask/claim response only."""
    projected = response.model_copy(deep=True)
    if not projected.citations:
        return projected
    for citation in projected.citations:
        citation.source_passages=[]
        citation.source_context=[]
        citation.excerpt=''
        citation.text=''
        citation.source_status='unlocated'
        citation.source_note='该引用未能与当前保单分块及页码对应，请核对原始合同。'
    try:
        folder = parsed_dir / projected.policy_id
        document = ParsedDocument.model_validate_json((folder/'parsed.json').read_text(encoding='utf-8'))
        chunks = ChunkedDocument.model_validate_json((folder/'chunks.json').read_text(encoding='utf-8'))
        if document.policy_id != projected.policy_id or chunks.policy_id != projected.policy_id:
            return projected
        source = _Source(document)
    except (OSError,ValueError):
        return projected
    from app.services.pdf_layout import get_pdf_layout, apply_source_layout
    layouts = get_pdf_layout(source_pdf) if source_pdf is not None else {}
    from app.services.table_projection import table_pages, apply_table_blocks
    projections = table_pages(source_pdf) if source_pdf is not None else {}
    by_id = {c.chunk_id:c for c in chunks.chunks}
    answer = getattr(projected,'answer',getattr(projected,'explanation',''))
    for citation in projected.citations:
        chunk = by_id.get(citation.chunk_id)
        # Do not trust source projections saved by an older version, a stale
        # chunk id, or a page range that no longer belongs to that chunk.
        if chunk is None or (chunk.page_start,chunk.page_end)!=(citation.page_start,citation.page_end):
            continue
        anchor = _literal_anchors(answer,citation.evidence_id,chunk.text)
        view = SummaryCitation(evidence_id=citation.evidence_id,chunk_id=citation.chunk_id,
            page_start=citation.page_start,page_end=citation.page_end,
            text=chunk.text,excerpt=anchor or chunk.text)
        source.enrich(view)
        for name in ('text','excerpt','source_status','source_passages','source_context','source_note'):
            setattr(citation,name,getattr(view,name))
        apply_source_layout(citation, layouts)
        apply_table_blocks(citation, projections)
        if not anchor:
            if citation.source_status=='located':
                citation.source_status='partial'
            citation.source_note='未自动确认本句对应的具体原文，以下按完整检索来源展开，请结合原始合同核对条件与例外。'+citation.source_note
    return projected
