"""Build the resolved retrieval-eval set for the golden document ``pingan_1810``.

Source of truth
---------------
* Stable human ground truth  -> ``test_data/golden_documents/pingan_1810/expected/retrieval_eval.json``
* Real official PDF          -> ``test_data/golden_documents/pingan_1810/original/pingan_1810_original.pdf``

Derived (never hand-written) artifacts
--------------------------------------
* ``expected/retrieval_eval_resolved.json`` -- same queries, but with
  ``expected_chunk_ids`` filled in for the *current* chunking configuration
  (chunk_size / chunk_overlap from app config).
* ``expected/retrieval_eval_report.md`` -- human-readable review sheet.

Design notes
------------
* The "current chunks" are **derived deterministically** from the original PDF via
  the production parser + chunker, so the mapping always reflects the live config
  (change chunk_size -> re-run -> ``expected_chunk_ids`` recompute). No chunks.json
  is persisted into ``data/``; nothing in the golden source is mutated.
* Mapping algorithm (deterministic):
    1. page-overlap filter: a chunk is a candidate iff its [page_start, page_end]
       overlaps any gold page of the evidence.
    2. anchor match: a candidate chunk is relevant iff it contains >= 1 anchor,
       compared with whitespace/newline normalization (substring).
    3. union the relevant chunks across all gold_evidence entries of a query.
  This allows an anchor that straddles a chunk boundary to mark *both* neighbouring
  chunks relevant, and lets multi_evidence queries accumulate several chunks.

Run:  python scripts/build_retrieval_eval.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Allow running as a standalone script: ensure the backend package root is importable.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.chunking.chunker import chunk_document
from app.config import settings
from app.parsers.pdf_parser import parse_pdf
from app.schemas.chunk import ChunkedDocument
from app.schemas.document import ParsedDocument

GOLDEN_DIR = (
    Path(__file__).resolve().parents[1]
    / "test_data"
    / "golden_documents"
    / "pingan_1810"
)
ORIGINAL_PDF = GOLDEN_DIR / "original" / "pingan_1810_original.pdf"
EVAL_PATH = GOLDEN_DIR / "expected" / "retrieval_eval.json"
RESOLVED_PATH = GOLDEN_DIR / "expected" / "retrieval_eval_resolved.json"
REPORT_PATH = GOLDEN_DIR / "expected" / "retrieval_eval_report.md"

VALID_DIFFICULTIES = frozenset(
    {"direct", "paraphrase", "colloquial", "hard", "multi_evidence"}
)

# Module-level cache so repeated calls within a process reuse the parsed/chunked doc.
_cache: dict = {}


def normalize(text: str) -> str:
    """Collapse all whitespace (incl. newlines) to nothing for robust substring matching."""
    return re.sub(r"\s+", "", text or "")


def golden_original_path() -> Path:
    return ORIGINAL_PDF


def golden_eval_path() -> Path:
    return EVAL_PATH


def golden_resolved_path() -> Path:
    return RESOLVED_PATH


def golden_report_path() -> Path:
    return REPORT_PATH


def load_eval() -> list[dict]:
    """Load the stable human ground-truth eval queries."""
    with open(EVAL_PATH, encoding="utf-8") as f:
        return json.load(f)


def build_golden_parsed() -> ParsedDocument:
    """Parse the real golden PDF (deterministic, native text layer)."""
    if "parsed" not in _cache:
        _cache["parsed"] = parse_pdf(
            ORIGINAL_PDF,
            "pingan_1810",
            settings.pdf_min_text_characters,
            settings.pdf_min_text_page_ratio,
        )
    return _cache["parsed"]


def build_golden_chunks() -> ChunkedDocument:
    """Chunk the golden PDF with the current production config (deterministic)."""
    if "chunks" not in _cache:
        parsed = build_golden_parsed()
        _cache["chunks"] = chunk_document(
            parsed, settings.chunk_size, settings.chunk_overlap
        )
    return _cache["chunks"]


def combined_document_text() -> str:
    """Whitespace-normalized full text (for anchor-presence checks)."""
    if "full_norm" not in _cache:
        _cache["full_norm"] = normalize(
            "\n".join(p.text for p in build_golden_parsed().pages)
        )
    return _cache["full_norm"]


def map_query(query: dict, chunks: ChunkedDocument) -> list[str]:
    """Resolve expected_chunk_ids for one query deterministically.

    Returns chunk ids in ascending document order.
    """
    relevant: list[str] = []
    for evidence in query.get("gold_evidence", []):
        pages = evidence.get("pages", [])
        anchors = evidence.get("anchors", [])
        if not pages or not anchors:
            continue
        lo, hi = min(pages), max(pages)
        for chunk in chunks.chunks:
            if chunk.page_end < lo or chunk.page_start > hi:
                continue  # page-overlap filter
            norm_text = normalize(chunk.text)
            if any(normalize(a) in norm_text for a in anchors):
                if chunk.chunk_id not in relevant:
                    relevant.append(chunk.chunk_id)
    # sort by numeric index embedded in chunk_id (policy-cNNNNN)
    def _idx(cid: str) -> int:
        try:
            return int(cid.rsplit("-c", 1)[1])
        except Exception:
            return 0

    return sorted(relevant, key=_idx)


def resolve(eval_items: list[dict], chunks: ChunkedDocument) -> list[dict]:
    """Return eval items with ``expected_chunk_ids`` filled deterministically."""
    resolved: list[dict] = []
    for item in eval_items:
        mapped = map_query(item, chunks)
        out = dict(item)
        out["expected_chunk_ids"] = mapped
        resolved.append(out)
    return resolved


def write_resolved(resolved: list[dict], path: Path = RESOLVED_PATH) -> None:
    path.write_text(
        json.dumps(resolved, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _preview(chunk_text: str, anchor: str, window: int = 36) -> str:
    """Return a short snippet of ``chunk_text`` centred on ``anchor`` (raw text)."""
    norm_text = normalize(chunk_text)
    pos = norm_text.find(normalize(anchor))
    if pos < 0:
        return chunk_text[: window * 2]
    # map normalized position back loosely by counting non-space chars
    kept = 0
    start = 0
    for i, ch in enumerate(chunk_text):
        if not ch.isspace():
            if kept == pos:
                start = i
                break
            kept += 1
    return chunk_text[start : start + window * 2].replace("\n", " ").strip()


def build_report(resolved: list[dict], chunks: ChunkedDocument) -> str:
    """Generate a human-readable review sheet."""
    by_id = {c.chunk_id: c for c in chunks.chunks}
    lines: list[str] = []
    lines.append("# pingan_1810 Retrieval Eval — Human Review\n")
    lines.append(
        "Generated by `scripts/build_retrieval_eval.py`. "
        "Ground truth in `retrieval_eval.json`; this file is derived and regenerable.\n"
    )
    for item in resolved:
        lines.append(f"## {item['id']}\n")
        lines.append(f"- **Query:** {item['query']}")
        lines.append(f"- **Intent:** `{item['intent']}`")
        lines.append(f"- **Difficulty:** `{item['difficulty']}`")
        gold = item.get("gold_evidence", [])
        lines.append(f"- **Gold evidence ({len(gold)}):**")
        for g in gold:
            lines.append(
                f"    - section `{g.get('section', '')}` · pages {g.get('pages', [])}"
            )
            for a in g.get("anchors", []):
                lines.append(f"        - “{a}”")
        mapped = item.get("expected_chunk_ids", [])
        lines.append(f"- **Mapped chunks ({len(mapped)}):**")
        for cid in mapped:
            chunk = by_id.get(cid)
            snippet = ""
            if chunk is not None:
                for g in gold:
                    for a in g.get("anchors", []):
                        if normalize(a) in normalize(chunk.text):
                            snippet = _preview(chunk.text, a)
                            break
                    if snippet:
                        break
            lines.append(f"    - `{cid}` (p{chunk.page_start}-{chunk.page_end}) {snippet}")
        if item.get("notes"):
            lines.append(f"- **Notes:** {item['notes']}")
        lines.append("")
    return "\n".join(lines)


def write_report(resolved: list[dict], chunks: ChunkedDocument, path: Path = REPORT_PATH) -> None:
    path.write_text(build_report(resolved, chunks), encoding="utf-8")


def run() -> dict:
    """Full pipeline: load -> build chunks -> resolve -> write resolved + report.

    Returns a small stats dict for callers / CLI.
    """
    eval_items = load_eval()
    chunks = build_golden_chunks()
    resolved = resolve(eval_items, chunks)
    write_resolved(resolved)
    write_report(resolved, chunks)

    counts = [len(r["expected_chunk_ids"]) for r in resolved]
    diff_dist: dict[str, int] = {}
    for r in resolved:
        diff_dist[r["difficulty"]] = diff_dist.get(r["difficulty"], 0) + 1
    unmapped = [r["id"] for r in resolved if not r["expected_chunk_ids"]]
    over = [
        (r["id"], len(r["expected_chunk_ids"]))
        for r in resolved
        if r["difficulty"] != "multi_evidence" and len(r["expected_chunk_ids"]) > 5
    ]
    return {
        "query_count": len(resolved),
        "difficulty_distribution": diff_dist,
        "avg_relevant": round(sum(counts) / len(counts), 3) if counts else 0,
        "min_relevant": min(counts) if counts else 0,
        "max_relevant": max(counts) if counts else 0,
        "unmapped_queries": unmapped,
        "over_mapped": over,
        "total_chunks": chunks.chunk_count,
    }


def main() -> None:
    stats = run()
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"\nResolved -> {RESOLVED_PATH}")
    print(f"Report   -> {REPORT_PATH}")


if __name__ == "__main__":
    main()
