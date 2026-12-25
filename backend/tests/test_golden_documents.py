"""Golden documents 回归测试。

读取 test_data/golden_documents/pingan_1810 下的真实公开官方文档，
对 parser / OCR 行为做稳定断言。

设计：
  - 结构类测试始终运行（不依赖 paddleocr）：
      * original 文件头、sha256、page_count 与 expected/metadata.json 一致
      * 原生文本含 native_parse_anchors
      * scanned.pdf 原生几乎无文本（image-only）
      * derived 文件存在且页数符合构造预期
  - 真实 OCR 测试用 @pytest.mark.ocr_smoke 门控：
      * 需要 paddleocr + paddlepaddle（首次会下载模型）
      * 验证 scanned / mixed 经真实 PaddleOCR 后 status=parsed、needs_ocr=False、
        页面顺序与锚点正确

注意：
  - 不把二进制 PDF 写进 pytest 临时 fixture；直接读 test_data/golden_documents。
  - 测试期间不写入正式 data/ 目录。
  - 若 test_data 下 PDF 缺失（如 git 策略只保存 manifest），结构测试按其依赖文件
    是否存在自行 skip，并提示如何重建。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import fitz
import pytest

GOLDEN = Path(__file__).resolve().parents[1] / "test_data" / "golden_documents" / "pingan_1810"
ORIGINAL = GOLDEN / "original" / "pingan_1810_original.pdf"
SCANNED = GOLDEN / "derived" / "pingan_1810_scanned.pdf"
MIXED = GOLDEN / "derived" / "pingan_1810_mixed.pdf"
METADATA = GOLDEN / "expected" / "metadata.json"
ANCHORS = GOLDEN / "expected" / "anchor_phrases.json"

pytestmark = pytest.mark.golden


def _load_json(p: Path) -> dict:
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- #
# A. original 完整性（始终运行，仅依赖 original 存在）
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def golden_present():
    if not ORIGINAL.is_file():
        pytest.skip(f"golden original 缺失: {ORIGINAL}（运行 python scripts/build_golden_documents.py 重建）")
    return True


@pytest.mark.golden_original
def test_original_pdf_header(golden_present):
    head = ORIGINAL.read_bytes()[:5]
    assert head == b"%PDF-", f"文件头异常: {head!r}"


@pytest.mark.golden_original
def test_original_sha256_matches_metadata(golden_present):
    import hashlib

    meta = _load_json(METADATA)
    h = hashlib.sha256()
    with open(ORIGINAL, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    assert h.hexdigest() == meta["sha256"], "original sha256 与 metadata.json 不一致（官方可能更新了条款）"


@pytest.mark.golden_original
def test_original_page_count_matches_metadata(golden_present):
    meta = _load_json(METADATA)
    doc = fitz.open(ORIGINAL)
    try:
        assert doc.page_count == meta["expected_page_count"], (
            f"页数变化：真实 {doc.page_count} vs metadata {meta['expected_page_count']}；"
            "以真实 PDF 为准并更新 metadata"
        )
    finally:
        doc.close()


@pytest.mark.golden_original
def test_original_native_text_has_anchors(golden_present):
    anchors = _load_json(ANCHORS)["native_parse_anchors"]
    doc = fitz.open(ORIGINAL)
    try:
        full = "".join(doc[i].get_text() for i in range(doc.page_count))
    finally:
        doc.close()
    missing = [a for a in anchors if a not in full]
    assert not missing, f"原生文本缺失锚点: {missing}"


# --------------------------------------------------------------------------- #
# B. derived 文件结构（始终运行，依赖 original + derived 存在）
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def derived_present():
    if not (ORIGINAL.is_file() and SCANNED.is_file() and MIXED.is_file()):
        pytest.skip("derived PDF 缺失（运行 python scripts/build_golden_documents.py 重建）")
    return True


@pytest.mark.golden_derived
def test_scanned_is_image_only(derived_present):
    """scanned.pdf 应为 image-only：原生几乎提取不到文字。"""
    doc = fitz.open(SCANNED)
    try:
        total = sum(len(doc[i].get_text().strip()) for i in range(doc.page_count))
        assert doc.page_count == 3, f"scanned 应为 3 页，实际 {doc.page_count}"
        assert total < 50, f"scanned 仍含原生文本 {total} 字符，不是 image-only"
    finally:
        doc.close()


@pytest.mark.golden_derived
def test_mixed_has_three_pages(derived_present):
    doc = fitz.open(MIXED)
    try:
        assert doc.page_count == 3, f"mixed 应为 3 页，实际 {doc.page_count}"
    finally:
        doc.close()


# --------------------------------------------------------------------------- #
# D. Golden 文档分块（始终运行，不涉及 OCR）
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def golden_parsed(golden_present):
    """对真实官方 PDF 做原生解析，供分块测试复用。"""
    from app.config import settings
    from app.parsers.pdf_parser import parse_pdf

    return parse_pdf(
        ORIGINAL,
        "pingan_1810",
        settings.pdf_min_text_characters,
        settings.pdf_min_text_page_ratio,
    )


@pytest.mark.golden_chunk
def test_golden_chunking_page_ranges_valid(golden_parsed):
    from app.chunking.chunker import chunk_document
    from app.config import settings

    out = chunk_document(golden_parsed, settings.chunk_size, settings.chunk_overlap)

    assert out.chunk_count > 0
    for chunk in out.chunks:
        assert 1 <= chunk.page_start <= chunk.page_end <= golden_parsed.page_count
        assert chunk.character_count == len(chunk.text)
        assert chunk.character_count <= settings.chunk_size
    starts = [c.page_start for c in out.chunks]
    assert starts == sorted(starts), "chunk 顺序必须随页号单调不减"


@pytest.mark.golden_chunk
def test_golden_chunking_preserves_all_anchors(golden_parsed):
    from app.chunking.chunker import chunk_document
    from app.config import settings

    out = chunk_document(golden_parsed, settings.chunk_size, settings.chunk_overlap)
    full = "\n".join(c.text for c in out.chunks)

    missing = [a for a in _load_json(ANCHORS)["native_parse_anchors"] if a not in full]
    assert not missing, f"分块后缺失锚点: {missing}"


@pytest.mark.golden_chunk
def test_golden_chunking_deterministic(golden_parsed):
    from app.chunking.chunker import chunk_document
    from app.config import settings

    first = chunk_document(golden_parsed, settings.chunk_size, settings.chunk_overlap)
    second = chunk_document(golden_parsed, settings.chunk_size, settings.chunk_overlap)

    assert first.model_dump() == second.model_dump()
    assert first.chunk_count == second.chunk_count


# --------------------------------------------------------------------------- #
# C. 真实 OCR 回归（门控：pytest -m ocr_smoke）
# --------------------------------------------------------------------------- #
def _parse_with_engine(pdf_path, ocr_engine):
    import shutil
    import tempfile

    from app.ocr.ocr_engine import build_ocr_engine
    from app.services.document_parser import DocumentParserService

    if ocr_engine and not callable(getattr(ocr_engine, "recognize", None)):
        ocr_engine = build_ocr_engine()
    td = tempfile.TemporaryDirectory()
    sv = Path(td.name) / "uploads"
    sp = Path(td.name) / "parsed"
    sv.mkdir(); sp.mkdir()
    pid = "golden"
    (sv / pid).mkdir()
    shutil.copy(pdf_path, sv / pid / "original.pdf")
    svc = DocumentParserService(uploads_dir=str(sv), parsed_dir=str(sp), ocr_engine=ocr_engine)
    out = svc.parse_policy(pid)
    return out, td


@pytest.mark.ocr_smoke
def test_scanned_ocr_with_real_engine(derived_present):
    if os.environ.get("KDBD_OCR_SMOKE") != "1":
        pytest.skip("需 KDBD_OCR_SMOKE=1 且 paddleocr 可导入才跑真实 OCR 回归")
    from app.ocr.ocr_engine import build_ocr_engine

    engine = build_ocr_engine()
    if engine is None:
        pytest.skip("未安装 paddleocr/paddlepaddle，跳过真实 OCR 回归")
    out, td = _parse_with_engine(SCANNED, engine)
    try:
        assert out.needs_ocr is False, "scanned OCR 后仍有缺文本页"
        assert out.page_count == 3
        assert all(p.has_text for p in out.pages), "存在 OCR 后仍为空页"
        full = "\n".join(p.text for p in out.pages)
        anchors = _load_json(ANCHORS)["ocr_anchors"]
        missing = [a for a in anchors if a not in full]
        assert not missing, f"OCR 输出缺失锚点: {missing}"
    finally:
        td.cleanup()


@pytest.mark.ocr_smoke
def test_mixed_ocr_with_real_engine(derived_present):
    if os.environ.get("KDBD_OCR_SMOKE") != "1":
        pytest.skip("需 KDBD_OCR_SMOKE=1 且 paddleocr 可导入才跑真实 OCR 回归")
    from app.ocr.ocr_engine import build_ocr_engine

    engine = build_ocr_engine()
    if engine is None:
        pytest.skip("未安装 paddleocr/paddlepaddle，跳过真实 OCR 回归")
    out, td = _parse_with_engine(MIXED, engine)
    try:
        assert out.needs_ocr is False, "mixed OCR 后仍有缺文本页"
        assert out.page_count == 3
        # 页序：page0 native(责任免除) / page1 scanned(OCR 宽限期) / page2 native(犹豫期)
        assert "责任免除" in out.pages[0].text
        assert "宽限期" in out.pages[1].text
        assert "犹豫期" in out.pages[2].text
    finally:
        td.cleanup()
