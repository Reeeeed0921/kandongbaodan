"""Deterministic summary evidence checks; these do not certify arbitrary semantics."""

from __future__ import annotations

import re

from app.schemas.evidence import EvidenceItem
from app.schemas.summary import SummaryCitation, resolve_citations


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def is_directory(text: str) -> bool:
    """Reject TOC entries, including dot leaders lost between lines by OCR."""
    leaders = re.findall(r"(?:[.．·]\s*){3,}|(?:…\s*){2,}", text)
    return len(leaders) >= 2 or ("条款目录" in compact(text) and bool(leaders))


def is_directory_only(text: str) -> bool:
    """Keep mixed TOC/body chunks; individual quotes still reject TOC leaders."""
    if not is_directory(text):
        return False
    leaders = list(re.finditer(r"(?:[.．·]\s*){3,}|(?:…\s*){2,}", text))
    tail = text[leaders[-1].end():]
    # Extracted body section numbers stand alone, followed by prose. TOC
    # entries keep the section number and title on the same line.
    return not any(len(compact(tail[m.end():])) >= 100
                   for m in re.finditer(r"(?:^|\n)\d+(?:\.\d+)+[ \t]*\n", tail))


def original_excerpt(text: str, quote: str) -> str | None:
    """Match only whitespace-insensitively, returning original source characters."""
    needle = compact(quote)
    if len(needle) < 2:
        return None
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    haystack = "".join(text[i] for i in positions)
    start = haystack.find(needle)
    if start < 0:
        return None
    return text[positions[start]:positions[start + len(needle) - 1] + 1]


def split_list_quote_at_footnote(text: str, quote: str) -> list[str] | None:
    """Recover exact spans around one numbered definition between list items.

    No substitutions or deleted quote characters are accepted. Only an inserted
    numbered '...指' footnote between semicolon-terminated numbered list items is
    permitted. The ordinary citation validator still checks every output span.
    """
    needle = compact(quote)
    positions = [i for i, ch in enumerate(text) if not ch.isspace()]
    source = ''.join(text[i] for i in positions)
    if len(needle) < 40 or needle in source:
        return None
    # Anchor at complete numbered-list boundaries, rather than matching digits
    # greedily (list item 3 can otherwise match footnote 31's first digit).
    for boundary in re.finditer(r'(?<=；)(?=\d+[.、])', needle):
        left, right = needle[:boundary.start()], needle[boundary.start():]
        if min(len(left), len(right)) < 20:
            continue
        start = source.find(left)
        while start >= 0:
            end = start + len(left)
            continuation = source.find(right, end)
            if continuation >= 0:
                gap = source[end:continuation]
                if (30 <= len(gap) <= 2000 and gap.endswith('。')
                        and re.match(r'^\d{1,2}[\u4e00-\u9fff]{1,10}指', gap)):
                    return [
                        text[positions[start]:positions[end - 1] + 1],
                        text[positions[continuation]:positions[continuation + len(right) - 1] + 1],
                    ]
            start = source.find(left, start + 1)
    return None


def resolve_grounded_citations(
    citation_ids: list[str], quotes: object, by_id: dict[str, EvidenceItem]
) -> tuple[list[str], list[SummaryCitation], bool]:
    ids, citations, ok = resolve_citations(citation_ids, by_id)
    if not ok or not isinstance(quotes, list):
        return [], [], False
    excerpts: dict[str, list[str]] = {}
    for item in quotes:
        if not isinstance(item, dict):
            return [], [], False
        eid, quote = item.get("evidence_id"), item.get("quote")
        if not isinstance(eid, str) or eid not in ids or not isinstance(quote, str):
            return [], [], False
        excerpt = original_excerpt(by_id[eid].text, quote)
        if excerpt is None or is_directory(excerpt):
            return [], [], False
        excerpts.setdefault(eid, []).append(excerpt)
    if set(excerpts) != set(ids):
        return [], [], False
    for citation in citations:
        citation.excerpt = "\n\n".join(dict.fromkeys(excerpts[citation.evidence_id]))
    return ids, citations, True


def temporal_claim_supported(claim: str, citations: list[SummaryCitation]) -> bool:
    """Check numeric periods and a known dangerous compression of agreement timing.

    Exact quotes are still required. This guard intentionally makes no assertion
    that all paraphrases or all legal conditions can be verified mechanically.
    """
    source = compact("\n".join(c.excerpt for c in citations))
    claim = compact(claim)
    duration = re.compile(r"\d+(?:\.\d+)?(?:个?月|日|天|年)")
    normalize = lambda s: s.replace("天", "日").replace("个月", "月")
    supported = {normalize(x) for x in duration.findall(source)}
    if any(normalize(x) not in supported for x in duration.findall(claim)):
        return False
    # “核定后10日” drops the separate agreement event in the reviewed sample.
    if re.search(r"达成[^。；]{0,30}协议[^。；]{0,15}\d+(?:日|天)", source):
        if re.search(r"核定(?:属于保险责任)?后\d+(?:日|天)", claim):
            return False
    if re.search(r"收到[^。；]{0,60}申请[^。；]{0,60}(?:证明|资料)[^。；]{0,10}后", source):
        if re.search(r"收到[^。；]{0,15}申请(?:书)?后\d+(?:日|天)", claim):
            return False
    return True


def temporal_qualifier_clauses(claim: str, citations: list[SummaryCitation]) -> list[str]:
    """Retain complete source sentences for periods asserted in a paraphrase.

    This preserves starting events, required materials, exceptions and outcomes.
    Keep each sentence verbatim; never transfer conditions to another deadline.
    """
    duration = re.compile(r"\d+(?:\.\d+)?(?:个?月|日|天|年)")
    normalize = lambda s: s.replace("天", "日").replace("个月", "月")
    claim_text = compact(claim)
    periods = {normalize(x) for x in duration.findall(claim_text)}
    clauses = []
    for citation in citations:
        for sentence in re.findall(r"[^。；]+[。；]?", citation.excerpt):
            text = compact(sentence)
            same_period = periods.intersection(normalize(x) for x in duration.findall(text))
            grace_exception = ("宽限期" in claim_text and "宽限期" in text
                               and "另有约定" in text)
            if text not in claim_text and (same_period or grace_exception):
                if sentence.strip() not in clauses:
                    clauses.append(sentence.strip())
    return clauses
