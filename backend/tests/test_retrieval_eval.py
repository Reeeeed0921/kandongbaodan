"""Retrieval Evaluation Set tests (Phase 5.5).

These tests audit the *stable ground truth* (retrieval_eval.json) and the
*auto-resolved mapping* (retrieval_eval_resolved.json) for the golden document
pingan_1810. They deliberately avoid any embedding / vector / model step --
this phase only builds the "exam paper + answer key".

No golden source file (original.pdf) is mutated, and nothing is written into
the formal ``data/`` directory.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import build_retrieval_eval as bre  # noqa: E402

pytestmark = pytest.mark.retrieval_eval

GOLDEN = PROJECT_ROOT / "test_data" / "golden_documents" / "pingan_1810"
ORIGINAL = GOLDEN / "original" / "pingan_1810_original.pdf"
EVAL_PATH = GOLDEN / "expected" / "retrieval_eval.json"
METADATA = GOLDEN / "expected" / "metadata.json"
EXPECTED_PAGE_COUNT = 33

VALID_DIFFICULTIES = {"direct", "paraphrase", "colloquial", "hard", "multi_evidence"}


@pytest.fixture(scope="module")
def golden_present():
    if not ORIGINAL.is_file():
        pytest.skip(f"golden original 缺失: {ORIGINAL}")
    return True


@pytest.fixture(scope="module")
def eval_items(golden_present):
    return bre.load_eval()


@pytest.fixture(scope="module")
def chunks(golden_present):
    return bre.build_golden_chunks()


@pytest.fixture(scope="module")
def resolved(eval_items, chunks):
    return bre.resolve(eval_items, chunks)


# --------------------------------------------------------------------------- #
# 1. 共 24 条
# --------------------------------------------------------------------------- #
def test_total_count(eval_items):
    assert len(eval_items) == 24


# --------------------------------------------------------------------------- #
# 2. id Q01..Q24 唯一
# --------------------------------------------------------------------------- #
def test_ids_unique_and_well_formed(eval_items):
    ids = [q["id"] for q in eval_items]
    assert len(ids) == len(set(ids)), "id 不唯一"
    expected = [f"Q{n:02d}" for n in range(1, 25)]
    assert sorted(ids) == expected, f"id 序列异常: {ids}"


# --------------------------------------------------------------------------- #
# 3. query 非空
# --------------------------------------------------------------------------- #
def test_query_non_empty(eval_items):
    for q in eval_items:
        assert isinstance(q.get("query"), str) and q["query"].strip(), f"{q['id']} query 为空"


# --------------------------------------------------------------------------- #
# 4. intent 非空
# --------------------------------------------------------------------------- #
def test_intent_non_empty(eval_items):
    for q in eval_items:
        assert isinstance(q.get("intent"), str) and q["intent"].strip(), f"{q['id']} intent 为空"


# --------------------------------------------------------------------------- #
# 5. difficulty 合法
# --------------------------------------------------------------------------- #
def test_difficulty_valid(eval_items):
    for q in eval_items:
        assert q.get("difficulty") in VALID_DIFFICULTIES, (
            f"{q['id']} difficulty 非法: {q.get('difficulty')}"
        )


# --------------------------------------------------------------------------- #
# 6. gold_evidence 非空
# --------------------------------------------------------------------------- #
def test_gold_evidence_non_empty(eval_items):
    for q in eval_items:
        ge = q.get("gold_evidence")
        assert isinstance(ge, list) and len(ge) >= 1, f"{q['id']} 缺少 gold_evidence"


# --------------------------------------------------------------------------- #
# 7. 每个 gold_evidence 都有 section / pages / anchors
# --------------------------------------------------------------------------- #
def test_gold_evidence_fields(eval_items):
    for q in eval_items:
        for g in q["gold_evidence"]:
            assert isinstance(g.get("section"), str) and g["section"].strip(), (
                f"{q['id']} gold_evidence 缺 section"
            )
            assert isinstance(g.get("pages"), list) and len(g["pages"]) >= 1, (
                f"{q['id']} gold_evidence 缺 pages"
            )
            assert isinstance(g.get("anchors"), list) and len(g["anchors"]) >= 1, (
                f"{q['id']} gold_evidence 缺 anchors"
            )


# --------------------------------------------------------------------------- #
# 8. 所有 pages 在 1..expected_page_count 范围
# --------------------------------------------------------------------------- #
def test_pages_in_range(eval_items):
    for q in eval_items:
        for g in q["gold_evidence"]:
            for p in g["pages"]:
                assert 1 <= p <= EXPECTED_PAGE_COUNT, (
                    f"{q['id']} page 越界: {p}"
                )


# --------------------------------------------------------------------------- #
# 9. 所有 anchor 在真实 ParsedDocument 中可定位（whitespace-normalized）
# --------------------------------------------------------------------------- #
def test_all_anchors_locatable(eval_items, golden_present):
    full = bre.combined_document_text()
    missing = []
    for q in eval_items:
        for g in q["gold_evidence"]:
            for a in g["anchors"]:
                if bre.normalize(a) not in full:
                    missing.append((q["id"], a))
    assert not missing, f"以下 anchor 在真实 PDF 中无法定位: {missing}"


# --------------------------------------------------------------------------- #
# 10. build 确定性：两次映射结果一致
# --------------------------------------------------------------------------- #
def test_mapping_deterministic(eval_items, chunks):
    first = [bre.map_query(q, chunks) for q in eval_items]
    second = [bre.map_query(q, chunks) for q in eval_items]
    assert first == second


# --------------------------------------------------------------------------- #
# 11. 24 条全部至少映射到 1 个 expected_chunk_id
# --------------------------------------------------------------------------- #
def test_all_queries_mapped(resolved):
    unmapped = [r["id"] for r in resolved if not r["expected_chunk_ids"]]
    assert not unmapped, f"以下 query 未映射到任何 chunk: {unmapped}"


# --------------------------------------------------------------------------- #
# 12. expected_chunk_id 全部真实存在于当前 chunks
# --------------------------------------------------------------------------- #
def test_expected_chunk_ids_exist(resolved, chunks):
    valid = {c.chunk_id for c in chunks.chunks}
    bad = []
    for r in resolved:
        for cid in r["expected_chunk_ids"]:
            if cid not in valid:
                bad.append((r["id"], cid))
    assert not bad, f"以下 chunk_id 不存在: {bad}"


# --------------------------------------------------------------------------- #
# 13. mapped chunk 的 page range 与 gold pages 至少有 overlap
# --------------------------------------------------------------------------- #
def test_mapped_chunks_overlap_gold_pages(resolved, chunks):
    by_id = {c.chunk_id: c for c in chunks.chunks}
    for r in resolved:
        gold_pages = [p for g in r["gold_evidence"] for p in g["pages"]]
        lo, hi = min(gold_pages), max(gold_pages)
        for cid in r["expected_chunk_ids"]:
            c = by_id[cid]
            overlap = not (c.page_end < lo or c.page_start > hi)
            assert overlap, (
                f"{r['id']} chunk {cid} (p{c.page_start}-{c.page_end}) "
                f"与 gold pages {gold_pages} 无 overlap"
            )


# --------------------------------------------------------------------------- #
# 14. 不允许普通 query 无理由映射到大量 chunks（>5 视为过度映射）
# --------------------------------------------------------------------------- #
def test_no_over_mapping(resolved):
    over = [
        (r["id"], len(r["expected_chunk_ids"]))
        for r in resolved
        if r["difficulty"] != "multi_evidence" and len(r["expected_chunk_ids"]) > 5
    ]
    assert not over, f"存在过度映射(>5)的普通 query: {over}"


# --------------------------------------------------------------------------- #
# 15. original.pdf / retrieval_eval.json 不被修改；build 不写 data/
# --------------------------------------------------------------------------- #
def test_source_files_not_modified(golden_present):
    # original.pdf sha256 必须等于 metadata（即未被改动的官方原件）
    meta = json_load(METADATA)
    h = hashlib.sha256()
    data = ORIGINAL.read_bytes()
    for block in (data[i : i + (1 << 20)] for i in range(0, len(data), 1 << 20)):
        h.update(block)
    assert h.hexdigest() == meta["sha256"], "original.pdf sha256 与 metadata 不一致（文件被改动？）"

    # 运行完整 build，确认 retrieval_eval.json 内容不变、data/parsed 不被写入
    before_eval = EVAL_PATH.read_bytes()
    before_data_parsed = sorted(os.listdir(PROJECT_ROOT / "data" / "parsed"))
    bre.run()
    after_eval = EVAL_PATH.read_bytes()
    after_data_parsed = sorted(os.listdir(PROJECT_ROOT / "data" / "parsed"))
    assert before_eval == after_eval, "retrieval_eval.json 被 build 脚本改动"
    assert before_data_parsed == after_data_parsed, "build 脚本向 data/parsed 写入了文件"


# --------------------------------------------------------------------------- #
# 16. 不污染正式 data/（data/parsed 仅含 .gitkeep）
# --------------------------------------------------------------------------- #
def test_no_data_pollution():
    parsed_dir = PROJECT_ROOT / "data" / "parsed"
    entries = [e for e in os.listdir(parsed_dir) if e != ".DS_Store"]
    assert entries == [".gitkeep"], f"data/parsed 被污染: {entries}"


# --------------------------------------------------------------------------- #
# 辅助 / report 存在性
# --------------------------------------------------------------------------- #
def json_load(p: Path):
    import json

    with open(p, encoding="utf-8") as f:
        return json.load(f)


def test_resolved_and_report_exist(golden_present):
    assert bre.golden_resolved_path().is_file(), "retrieval_eval_resolved.json 未生成"
    assert bre.golden_report_path().is_file(), "retrieval_eval_report.md 未生成"


def test_report_has_all_queries(golden_present):
    text = bre.golden_report_path().read_text(encoding="utf-8")
    for n in range(1, 25):
        assert f"## Q{n:02d}" in text, f"report 缺少 Q{n:02d}"
