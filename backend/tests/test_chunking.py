"""第五阶段：Document Chunking 单元测试。

覆盖要求：
    A 单页短文本 -> 1 chunk
    B 单页长文本 -> 多 chunk + overlap 正确
    C 多页文档 -> 页面顺序保持
    D 跨页 chunk -> page_start / page_end 正确
    E 中文文本 -> 不乱码
    F 空页 -> 不产生无意义空 chunk
    G 最后一块不足 chunk_size -> 正确保留
    H deterministic -> 相同输入多次运行结果完全一致
    I original.pdf / parsed.json 不被修改
    J 不污染正式 data 测试环境

隔离约定：
    - 所有 service 测试使用 tmp_path，绝不写正式 data/
    - 不加载 PaddleOCR（parser 注入 ocr_engine=None）
"""

from __future__ import annotations

import json
import uuid

import fitz
import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_chunker_service, get_parser_service, get_storage
from app.chunking.chunker import chunk_document
from app.config import settings
from app.main import app
from app.schemas.document import PageText, ParsedDocument
from app.services.document_chunker import (
    CHUNKED_FILENAME,
    DocumentChunkerService,
)
from app.services.document_parser import PARSED_FILENAME, DocumentParserService
from app.services.policy_storage import PolicyStorage

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _doc(pages: list[str], policy_id: str = "test-policy") -> ParsedDocument:
    """按页构造 ParsedDocument（页码从 1 开始）。"""
    page_objs = [
        PageText(
            page_number=i + 1,
            text=text,
            character_count=len(text),
            has_text=bool(text.strip()),
        )
        for i, text in enumerate(pages)
    ]
    return ParsedDocument(
        policy_id=policy_id,
        source_file="original.pdf",
        page_count=len(page_objs),
        total_characters=sum(len(t) for t in pages),
        needs_ocr=False,
        pages=page_objs,
    )


def _make_pdf(path, pages_text: list[str], fontname: str = "china-s") -> None:
    """生成一份含中文的原生文本 PDF（不引入字体文件）。"""
    doc = fitz.open()
    for text in pages_text:
        page = doc.new_page()
        y = 72
        for line in [text[i : i + 40] for i in range(0, len(text), 40)] or [""]:
            if line:
                page.insert_text((72, y), line, fontsize=11, fontname=fontname)
            y += 20
    doc.save(str(path))
    doc.close()


@pytest.fixture
def client(tmp_path):
    """TestClient + 依赖注入替换，隔离到 tmp_path。"""
    uploads = tmp_path / "uploads"
    parsed = tmp_path / "parsed"
    uploads.mkdir()
    parsed.mkdir()

    storage = PolicyStorage(base_dir=uploads)
    parser = DocumentParserService(uploads_dir=uploads, parsed_dir=parsed, ocr_engine=None)
    chunker = DocumentChunkerService(parsed_dir=parsed, chunk_size=100, chunk_overlap=20)

    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_parser_service] = lambda: parser
    app.dependency_overrides[get_chunker_service] = lambda: chunker

    with TestClient(app) as c:
        yield c, uploads, parsed

    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- #
# A. 单页短文本 -> 1 chunk
# --------------------------------------------------------------------------- #
def test_A_single_short_page_yields_one_chunk():
    doc = _doc(["犹豫期为20日。"])
    out = chunk_document(doc, chunk_size=800, chunk_overlap=120)

    assert out.chunk_count == 1
    assert out.chunks[0].text == "犹豫期为20日。"
    assert out.chunks[0].page_start == 1
    assert out.chunks[0].page_end == 1
    assert out.chunks[0].character_count == len("犹豫期为20日。")


# --------------------------------------------------------------------------- #
# B. 单页长文本 -> 多 chunk + overlap 正确
# --------------------------------------------------------------------------- #
def test_B_long_page_multiple_chunks_and_overlap():
    text = "".join(f"第{i:03d}条条款内容示例。" for i in range(60))  # 720 字
    doc = _doc([text])
    size, overlap = 100, 20
    out = chunk_document(doc, chunk_size=size, chunk_overlap=overlap)

    assert out.chunk_count > 1
    # 步长 = size - overlap = 80：相邻块起点差 80
    assert len(text) == 720
    # overlap：后一块开头 20 字 == 前一块结尾 20 字
    for prev, nxt in zip(out.chunks, out.chunks[1:]):
        assert nxt.text[:overlap] == prev.text[-overlap:]
    # 除最后一块外都是满块
    for chunk in out.chunks[:-1]:
        assert chunk.character_count == size
    assert out.chunks[-1].character_count <= size


# --------------------------------------------------------------------------- #
# C. 多页文档 -> 页面顺序保持
# --------------------------------------------------------------------------- #
def test_C_multi_page_preserves_order():
    pages = ["第一页内容" + "一" * 60, "第二页内容" + "二" * 60, "第三页内容" + "三" * 60]
    out = chunk_document(_doc(pages), chunk_size=40, chunk_overlap=0)

    joined = "".join(c.text for c in out.chunks)
    assert joined.index("第一页内容") < joined.index("第二页内容") < joined.index("第三页内容")

    starts = [c.page_start for c in out.chunks]
    assert starts == sorted(starts), "chunk 顺序必须随页号单调不减"


# --------------------------------------------------------------------------- #
# D. 跨页 chunk -> page_start / page_end 正确
# --------------------------------------------------------------------------- #
def test_D_cross_page_chunk_records_page_range():
    # 30 + 分隔符 + 30 = 61 字符；窗口 40 必然跨页
    out = chunk_document(_doc(["A" * 30, "B" * 30]), chunk_size=40, chunk_overlap=0)

    assert out.chunk_count == 2
    first = out.chunks[0]
    assert first.page_start == 1
    assert first.page_end == 2, "首个 chunk 跨到第 2 页"
    assert out.chunks[1].page_start == 2
    assert out.chunks[1].page_end == 2
    # 每个 chunk 的 page_start <= page_end
    for c in out.chunks:
        assert c.page_start <= c.page_end


# --------------------------------------------------------------------------- #
# E. 中文文本 -> 不乱码
# --------------------------------------------------------------------------- #
def test_E_chinese_text_not_garbled():
    text = "犹豫期内您可以要求全额退还保险费，责任免除条款详见本合同。"
    out = chunk_document(_doc([text * 5]), chunk_size=50, chunk_overlap=10)

    joined = "".join(c.text for c in out.chunks)
    assert "\ufffd" not in joined, "出现 U+FFFD 替换字符，说明编码被破坏"
    assert joined.encode("utf-8").decode("utf-8") == joined
    for phrase in ("犹豫期", "责任免除", "保险费"):
        assert phrase in joined
    # 去掉页分隔与 overlap 重复后仍能还原原文关键片段
    assert text in joined


# --------------------------------------------------------------------------- #
# F. 空页 -> 不产生无意义空 chunk
# --------------------------------------------------------------------------- #
def test_F_empty_pages_produce_no_empty_chunks():
    out = chunk_document(_doc(["", "   ", "真实条款内容", ""]), chunk_size=100, chunk_overlap=10)

    assert out.chunk_count == 1
    assert out.chunks[0].text.strip() == "真实条款内容"
    assert all(c.text.strip() for c in out.chunks)


def test_F_all_pages_empty_yields_zero_chunks():
    out = chunk_document(_doc(["", "   ", ""]), chunk_size=100, chunk_overlap=10)
    assert out.chunk_count == 0
    assert out.chunks == []


# --------------------------------------------------------------------------- #
# G. 最后一块不足 chunk_size -> 正确保留
# --------------------------------------------------------------------------- #
def test_G_trailing_partial_chunk_is_kept():
    out = chunk_document(_doc(["字" * 105]), chunk_size=50, chunk_overlap=0)

    assert out.chunk_count == 3
    assert out.chunks[0].character_count == 50
    assert out.chunks[1].character_count == 50
    assert out.chunks[2].character_count == 5
    assert out.chunks[2].text == "字" * 5


# --------------------------------------------------------------------------- #
# H. deterministic
# --------------------------------------------------------------------------- #
def test_H_deterministic_across_runs():
    doc = _doc(["第一段内容" * 30, "第二段内容" * 30, "第三段内容" * 30])

    first = chunk_document(doc, chunk_size=80, chunk_overlap=20)
    second = chunk_document(doc, chunk_size=80, chunk_overlap=20)

    assert first.model_dump() == second.model_dump()
    ids = [c.chunk_id for c in first.chunks]
    assert ids == [c.chunk_id for c in second.chunks]
    assert len(set(ids)) == len(ids), "chunk_id 必须唯一"


def test_H_invalid_params_raise():
    doc = _doc(["内容"])
    with pytest.raises(ValueError):
        chunk_document(doc, chunk_size=0, chunk_overlap=0)
    with pytest.raises(ValueError):
        chunk_document(doc, chunk_size=50, chunk_overlap=50)  # overlap >= size
    with pytest.raises(ValueError):
        chunk_document(doc, chunk_size=50, chunk_overlap=-1)


# --------------------------------------------------------------------------- #
# I. original.pdf / parsed.json 不被修改
# --------------------------------------------------------------------------- #
def test_I_parsed_json_not_modified_by_chunking(tmp_path):
    parsed_dir = tmp_path / "parsed"
    policy_id = str(uuid.uuid4())
    (parsed_dir / policy_id).mkdir(parents=True)

    doc = _doc(["条款内容示例" * 20], policy_id=policy_id)
    parsed_file = parsed_dir / policy_id / PARSED_FILENAME
    parsed_file.write_text(
        json.dumps(doc.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    before = parsed_file.read_bytes()

    svc = DocumentChunkerService(parsed_dir=parsed_dir, chunk_size=50, chunk_overlap=10)
    svc.chunk_policy(policy_id)

    assert parsed_file.read_bytes() == before, "parsed.json 不允许被分块流程修改"
    assert (parsed_dir / policy_id / CHUNKED_FILENAME).is_file()


def test_I_end_to_end_original_pdf_unchanged(client, tmp_path):
    client_app, uploads, parsed = client

    pdf_path = tmp_path / "sample.pdf"
    body = "犹豫期为20日，犹豫期内您可以要求全额退还保险费。" * 6
    _make_pdf(pdf_path, [body, body])

    with open(pdf_path, "rb") as f:
        up = client_app.post(
            "/api/v1/policies/upload", files={"file": ("s.pdf", f, "application/pdf")}
        )
    assert up.status_code == 200, up.text
    policy_id = up.json()["policy_id"]

    original_file = uploads / policy_id / "original.pdf"
    original_before = original_file.read_bytes()

    assert client_app.post(f"/api/v1/policies/{policy_id}/parse").status_code == 200
    parsed_file = parsed / policy_id / PARSED_FILENAME
    parsed_before = parsed_file.read_bytes()

    resp = client_app.post(f"/api/v1/policies/{policy_id}/chunk")
    assert resp.status_code == 200, resp.text
    assert resp.json()["chunk_count"] > 0

    assert original_file.read_bytes() == original_before, "original.pdf 不允许被修改"
    assert parsed_file.read_bytes() == parsed_before, "parsed.json 不允许被修改"


def test_I_chunk_requires_parsed_first(client):
    client_app, _uploads, _parsed = client
    unknown = str(uuid.uuid4())
    resp = client_app.post(f"/api/v1/policies/{unknown}/chunk")
    assert resp.status_code == 404


# --------------------------------------------------------------------------- #
# J. 不污染正式 data 测试环境
# --------------------------------------------------------------------------- #
def test_J_no_pollution_of_real_data_dirs():
    for directory in (settings.uploads_dir, settings.parsed_dir):
        files = [p for p in directory.rglob("*") if p.is_file()] if directory.exists() else []
        offenders = [str(p) for p in files if p.name != ".gitkeep"]
        assert not offenders, f"正式 data 目录被污染：{offenders}"
