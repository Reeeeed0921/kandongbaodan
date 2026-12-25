"""Conservative read-only evidence display, grounded in the current parsed PDF.

This verifies source location, not the legal/semantic completeness of an answer.
No generated paraphrases are labelled as original quotations. Uncertain clause
boundaries use complete source pages; unresolved references remain explicit.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
import re
from pydantic import BaseModel

from app.schemas.document import ParsedDocument
from app.schemas.summary import PolicySummaryResponse, SourcePassage, SummaryCitation


_CLAUSE = re.compile(r"(?m)^[ \t]*(第[零〇一二三四五六七八九十百千万\d]+[条章节])[ \t]+([^\n]{1,60})$")
_NUMBERED = re.compile(r"(?m)^[ \t]*(\d+(?:\.\d+){1,3})(?:[ \t]+([^\n]{1,60})|[ \t]*$)")
_TOP_LEVEL = re.compile(r"(?m)^[ \t]*(\d+)[.．][ \t]*([^\d\n][^\n]{1,35})$")
_CHAPTER_MARK = re.compile(r"(?m)^[ \t]*[\ue000-\uf8ff][ \t]*\n([^\n]{2,35})\n(?=这部分|本部分|本章)")
_CONTENTS = re.compile(r"(?mi)^[ \t\ue000-\uf8ff]*(?:条款目录|目录|table of contents|contents)[ \t:：]*$")
_ANNEX = re.compile(r'(?m)^[ \t]*(附表[ \t]*\d+)[ \t]*[：:]?[ \t]*(?:\n([^\n]{2,35}))?$')
_REFERENCE = re.compile(r"第[零〇一二三四五六七八九十百千万\d]+条")


def _references(text: str) -> set[str]:
    # A section heading is a location, not a cross-reference to that section.
    text = _compact(_NUMBERED.sub('', _CLAUSE.sub('', text)))
    return set(_REFERENCE.findall(text)) | set(re.findall(
        r"(?:第|本合同|本附加险|详见|按照|依据|根据)(\d+(?:\.\d+){1,3})(?:条)?", text,
    )) | set(re.findall(r'[“「"](\d+(?:\.\d+)*)(?=[.．\s][\u4e00-\u9fff])', text)) | set(re.findall(r'附表\d+',text))


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


@dataclass(frozen=True)
class _Section:
    start: int
    end: int
    title: str
    key: str
    chapter: bool = False
    content_start: int | None = None


class _Source:
    def __init__(self, document: ParsedDocument):
        self.pages = sorted(document.pages, key=lambda page: page.page_number)
        self.starts = []
        self.directory_ranges = []
        self.text = ""
        for page in self.pages:
            self.starts.append(len(self.text))
            contents = _CONTENTS.search(page.text)
            if contents:
                self.directory_ranges.append((len(self.text) + contents.start(), len(self.text) + len(page.text)))
            self.text += page.text + "\n\n"
        self.positions = [i for i, character in enumerate(self.text) if not character.isspace()]
        self.compact = "".join(self.text[i] for i in self.positions)
        headers = []
        chapter_titles = {}
        for match in _TOP_LEVEL.finditer(self.text):
            if self.in_directory(match.start(), match.end()):
                chapter_titles[_compact(match.group(2))] = match.group(1)
        for pattern in (_CLAUSE, _NUMBERED):
            for match in pattern.finditer(self.text):
                if self.in_directory(match.start(), match.end()):
                    continue
                title = match.group(0).strip()
                if pattern is _NUMBERED and not match.group(2):
                    # Native PDF text often places the identifier and title on
                    # separate lines. The heading label must not be just 1.2.
                    tail = self.text[match.end():].lstrip('\n')
                    parts = []
                    for line in tail.split('\n')[:3]:
                        line = line.strip()
                        if not re.fullmatch(r'[\u4e00-\u9fffA-Za-z（）()、·—\-]{1,25}', line) or len(''.join(parts)+line)>30:
                            break
                        parts.append(line)
                    if parts:
                        title = match.group(1) + ' ' + ''.join(parts)
                if not re.search(r"[.．·]{3,}|…{2,}", title):
                    headers.append((match.start(), title, match.group(1), False, match.start()))
        # Wingdings chapter numbers survive PDF extraction as private-use
        # characters. Their short title + chapter introduction is a boundary,
        # not part of the preceding numbered provision.
        for match in _CHAPTER_MARK.finditer(self.text):
            if not self.in_directory(match.start(), match.end()):
                title = match.group(1).strip()
                key = chapter_titles.get(_compact(title), f'chapter@{match.start()}')
                headers.append((match.start(), f'{key} {title}' if key.isdigit() else title, key, True, match.start(1)))
        for match in _ANNEX.finditer(self.text):
            if not self.in_directory(match.start(),match.end()):
                key=_compact(match.group(1))
                title=key+' '+(match.group(2) or '').strip()
                headers.append((match.start(),title.strip(),key,True,match.start()))
        for match in _TOP_LEVEL.finditer(self.text):
            if self.in_directory(match.start(), match.end()):
                continue
            title = match.group(2).strip()
            if chapter_titles and chapter_titles.get(_compact(title)) != match.group(1):
                continue
            if re.search(r'[，。；！？;!?]', title):
                continue
            # A short top-level heading needs an immediately following child;
            # this avoids turning ordinary numbered list sentences into titles.
            following = self.text[match.end():match.end()+180]
            if re.search(r'(?m)^\s*'+re.escape(match.group(1))+r'\.\d+(?:\s|$)', following):
                headers.append((match.start(), match.group(0).strip(), match.group(1), True, match.start()))
        headers.sort()
        # An annex is a complete table, including numbered explanatory notes.
        # Decimal cells (e.g. visual acuity 0.3 / 0.1) are table data, not new
        # contract clauses. Keep all pages until the next annex/chapter.
        bounded_headers = []
        inside_annex = False
        for header in headers:
            if header[3]:
                inside_annex = header[2].startswith('附表')
            if not inside_annex or header[3]:
                bounded_headers.append(header)
        headers = bounded_headers
        self.sections = [
            _Section(start, headers[index + 1][0] if index + 1 < len(headers) else len(self.text), title, key, chapter, content_start)
            for index, (start, title, key, chapter, content_start) in enumerate(headers)
        ]
        self.by_key: dict[str, list[_Section]] = {}
        for section in self.sections:
            self.by_key.setdefault(section.key, []).append(section)
        self.notes = []
        # Superscript references are flattened by native PDF extraction. Keep
        # the original footnote spans separately instead of stitching them into
        # the body quotation or silently losing their definitions.
        note_pattern = re.compile(r'(?m)^(\d{1,2})[ \t]+([0-9A-Za-z\u4e00-\u9fff（）()、/－\- \t]{1,30}?)(?=指|是指|：)')
        for page, start in zip(self.pages, self.starts):
            matches = list(note_pattern.finditer(page.text))
            for i, match in enumerate(matches):
                end = matches[i+1].start() if i+1<len(matches) else len(page.text)
                self.notes.append((match.group(1), match.group(2).strip(), start+match.start(), start+end))
        self._body_cache = {}
        self._note_cache = {}
        self.incomplete = (document.needs_ocr or any(not p.text.strip() and not p.is_blank for p in self.pages)
            or [p.page_number for p in self.pages] != list(range(1, document.page_count + 1)))

    def in_directory(self, start: int, end: int) -> bool:
        return any(left < end and start < right for left, right in self.directory_ranges)

    def _page_at(self, offset: int) -> int:
        return self.pages[max(0, bisect_right(self.starts, offset) - 1)].page_number

    def matches(self, quote: str, first: int, last: int) -> list[tuple[int, int]]:
        needle = _compact(quote)
        if len(needle) < 2:
            return []
        result = []
        position = self.compact.find(needle)
        while position >= 0:
            start = self.positions[position]
            end = self.positions[position + len(needle) - 1] + 1
            if first <= self._page_at(start) and self._page_at(end - 1) <= last and not self.in_directory(start, end):
                result.append((start, end))
            position = self.compact.find(needle, position + 1)
        return result

    def span_pages(self, start: int, end: int, title: str, related=False, *, include_notes=False, parent_title='') -> list[SourcePassage]:
        result = []
        for index, page in enumerate(self.pages):
            page_start = self.starts[index]
            page_end = page_start + len(page.text)
            left, right = max(start, page_start), min(end, page_end)
            intervals = [(left,right)] if left < right else []
            if not intervals:
                continue
            if not include_notes:
                for _,_,note_start,note_end in self.notes:
                    pieces=[]
                    for a,b in intervals:
                        if note_end<=a or b<=note_start:
                            pieces.append((a,b))
                        else:
                            if a<note_start:pieces.append((a,note_start))
                            if note_end<b:pieces.append((note_end,b))
                    intervals=pieces
            for a,b in intervals:
                text = self.text[a:b].strip()
                if text:
                    result.append(SourcePassage(text=text, page_start=page.page_number,
                        page_end=page.page_number, title=title, related=related,parent_title=parent_title))
        return result

    def section_body(self, section: _Section) -> str:
        # Only used to discover explicit references. Display still keeps every
        # contiguous source span separate, including page and footnote gaps.
        if section not in self._body_cache:
            self._body_cache[section] = '\n'.join(p.text for p in self.span_pages(section.start,section.end,section.title))
        return self._body_cache[section]

    def referenced_notes(self, section: _Section):
        if section in self._note_cache:
            return self._note_cache[section]
        texts=[_compact(self.section_body(section))]
        selected=[]
        changed=True
        while changed:
            changed=False
            for note in self.notes:
                if note in selected:
                    continue
                number,term,start,end=note
                if any(re.search(re.escape(_compact(term))+re.escape(number)+r'(?!\d)',t)
                       or f'脚注{number}' in t for t in texts):
                    selected.append(note);texts.append(_compact(self.text[start:end]));changed=True
        self._note_cache[section]=selected
        return selected

    def full_pages(self, first: int, last: int) -> list[SourcePassage]:
        return [SourcePassage(text=page.text, page_start=page.page_number, page_end=page.page_number,
                    title="引用页原文") for page in self.pages if first <= page.page_number <= last and page.text.strip()]

    def complete_sections(self, section: _Section) -> list[_Section]:
        parent = next((s for s in reversed(self.sections)
            if s.start <= section.start and s.key.endswith('条')), None)
        if parent is not None:
            following = [s.start for s in self.sections
                if s.start > parent.start and (s.chapter or s.key.endswith(('条', '章', '节')))]
            bound = min(following) if following else len(self.text)
            if section.start < bound:
                return [s for s in self.sections if parent.start <= s.start < bound]
        if re.fullmatch(r'\d+(?:\.\d+)+', section.key):
            ancestors = [s for s in self.sections if s.start <= section.start and not s.chapter
                and section.key.startswith(s.key + '.')
                and all(not t.chapter and t.key.startswith(s.key+'.')
                    for t in self.sections if s.start < t.start <= section.start)]
            # Ancestor preambles remain visible, but a waiting-period subclause
            # does not inherit all the separate benefit/disease-list siblings.
            parent = section
            # Scope by position as well as identifier. The same 1.2 may occur
            # again in an appendix or another attached contract.
            following = [s.start for s in self.sections if s.start > parent.start
                and (s.chapter or not s.key.startswith(parent.key+'.'))]
            bound = min(following) if following else len(self.text)
            return sorted(ancestors, key=lambda s:s.start) + [s for s in self.sections if parent.start <= s.start < bound]
        return [section]

    def enrich(self, citation: SummaryCitation) -> None:
        citation.source_context = self.full_pages(citation.page_start, citation.page_end)
        quote = citation.excerpt.strip()
        if not quote:
            citation.source_status = "unlocated"
            citation.source_note = "未提供可定位的直接引文，以下展示引用页原文，请核对本项结论。"
            citation.source_passages = citation.source_context
            return
        spans = self.matches(quote, citation.page_start, citation.page_end)
        if not spans:
            # Legacy cached excerpts may contain several distinct direct spans.
            # Keep them distinct; never turn the concatenation into a fake quote.
            pieces = [piece for piece in re.split(r"\n\s*\n", quote) if piece.strip()]
            for piece in pieces:
                found = self.matches(piece, citation.page_start, citation.page_end)
                if not found:
                    citation.source_status = "unlocated"
                    citation.source_note = "引文未能与当前引用页完整匹配，以下展示引用页原文，需人工核对。"
                    citation.source_passages = citation.source_context
                    return
                spans.extend(found)
        core: list[_Section] = []
        page_fallback = False
        loose = []
        for start, end in spans:
            direct_note = next((n for n in self.notes if n[2] <= start and end <= n[3]),None)
            if direct_note:
                number,term,left,right=direct_note
                loose.extend(self.span_pages(left,right,f'脚注{number} {term}',include_notes=True))
                continue
            covering = [s for s in self.sections if s.start < end and start < s.end]
            # Prefix tables/unnumbered material have no reliable clause boundary.
            if not covering or start < covering[0].start:
                page_fallback = True
                loose.extend(self.full_pages(self._page_at(start), self._page_at(end - 1)))
            for section in covering:
                # A subclause may inherit prerequisites introduced by its
                # parent. Keep the enclosing article and its child sections.
                for member in self.complete_sections(section):
                    if member not in core:
                        core.append(member)
        core.sort(key=lambda s: s.start)
        selected = list(core)
        unresolved = False
        # Page fallback already preserves all table labels. Follow references
        # in the matched direct quote, not in unrelated rows on the same page.
        for key in sorted(_references(quote)) if loose else ():
            linked = self.by_key.get(key, [])
            if len(linked) != 1:
                unresolved = True
            else:
                selected.extend(s for s in self.complete_sections(linked[0]) if s not in selected)
        index = 0
        while index < len(selected):
            section = selected[index]
            index += 1
            body = self.section_body(section) + '\n' + '\n'.join(
                self.text[start:end] for _,_,start,end in self.referenced_notes(section))
            for key in sorted(_references(body)):
                if key == section.key:
                    continue
                linked = self.by_key.get(key, [])
                if len(linked) != 1:
                    unresolved = True
                else:
                    selected.extend(s for s in self.complete_sections(linked[0]) if s not in selected)
        passages = list(loose)
        for section in core:
            passages.extend(self.span_pages(section.content_start if section.content_start is not None else section.start,
                section.end, section.title))
        for number,term,start,end in self.notes:
            if any((number,term,start,end) in self.referenced_notes(s) for s in core):
                passages.extend(self.span_pages(start,end,f'脚注{number} {term}',True,include_notes=True))
        for section in sorted((s for s in selected if s not in core),key=lambda s:s.start):
            # Secondary chapters stay intact, including their own footnotes.
            # Any definition located elsewhere remains nested under that chapter
            # instead of appearing as an unexplained top-level waiting rule.
            passages.extend(self.span_pages(section.content_start if section.content_start is not None else section.start,
                section.end,section.title,True,include_notes=True))
            for number,term,start,end in self.notes:
                if (number,term,start,end) in self.referenced_notes(section) and not (section.start<=start and end<=section.end):
                    passages.extend(self.span_pages(start,end,f'脚注{number} {term}',True,
                        include_notes=True,parent_title=section.title))
        # Deduplicate only identical original spans at the same source page.
        seen = set()
        citation.source_passages = []
        for passage in passages:
            identity = (passage.page_start, passage.text, passage.parent_title)
            if identity not in seen:
                seen.add(identity)
                citation.source_passages.append(passage)
        # Reformatting must never discard any validated direct quote. If a
        # boundary rule cannot preserve it, display the exact matching pages
        # with an explicit context label instead of certifying a short excerpt.
        shown=[_compact(p.text) for p in citation.source_passages]
        grouped={}
        for p in citation.source_passages:
            grouped.setdefault((p.title,p.related,p.parent_title),[]).append(p)
        shown.extend(_compact(''.join(p.text for p in sorted(group,key=lambda p:p.page_start))) for group in grouped.values())
        pieces=[_compact(p) for p in re.split(r'\n\s*\n',quote) if p.strip()]
        if not all(any(piece in text for text in shown) for piece in pieces):
            citation.source_passages=self.full_pages(min(self._page_at(a) for a,b in spans),max(self._page_at(b-1) for a,b in spans))
            citation.source_status='page_context'
            citation.source_note='条款边界尚未完整确认，为保留直接引文及条件，以下展示对应页全文，请核对原始合同。'
            return
        if unresolved or self.incomplete:
            citation.source_status = "partial"
            citation.source_note = "部分关联条款未能唯一定位或页面文字不完整，请结合原始合同核对，必要时补充材料。"
        elif page_fallback:
            citation.source_status = "page_context"
            citation.source_note = "未确认独立条款边界，为保留表格标签和条件，展示相关页原文。"
        else:
            citation.source_status = "located"
            citation.source_note = "原文按条款范围展示；关联条款另列，来源定位不等于结论已获最终核定。"


def enrich_summary_evidence(response: PolicySummaryResponse, parsed_dir: Path, source_pdf: Path | None = None) -> PolicySummaryResponse:
    """Work on a copy; old cached answers and their evidence IDs stay untouched."""
    response = response.model_copy(deep=True)
    try:
        document = ParsedDocument.model_validate_json((parsed_dir / response.policy_id / "parsed.json").read_text(encoding="utf-8"))
        if document.policy_id != response.policy_id or not document.pages:
            return response
        source = _Source(document)
    except (OSError, ValueError):
        return response

    from app.services.pdf_layout import get_pdf_layout, apply_source_layout
    layouts = get_pdf_layout(source_pdf) if source_pdf is not None else {}
    from app.services.table_projection import table_pages, apply_table_blocks
    projections = table_pages(source_pdf) if source_pdf is not None else {}

    def visit(value):
        if isinstance(value, SummaryCitation):
            source.enrich(value)
            apply_source_layout(value, layouts)
            apply_table_blocks(value, projections)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, BaseModel):
            for name in type(value).model_fields:
                visit(getattr(value, name))
    visit(response)
    return response
