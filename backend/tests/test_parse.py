"""PDF 原生文本解析测试。

测试 PDF 全部由 PyMuPDF 在 tmp_path 中动态生成，不提交任何真实保单文件。
解析产物写入临时目录，不污染正式的 data/uploads 与 data/parsed。
"""

import json
from pathlib import Path
from typing import Iterator

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_parser_service, get_read_parser_service, get_storage
from app.config import settings
from app.main import app
from app.services.document_parser import PARSED_FILENAME, DocumentParserService
from app.services.policy_storage import ORIGINAL_FILENAME, PolicyStorage

UPLOAD_URL = "/api/v1/policies/upload"

# 页面首行标记（用于验证中文提取），使用 PyMuPDF 内置简体中文字体
PAGE_ONE_MARKER = "保险期间为终身"
PAGE_TWO_MARKER = "保险费交费期间为20年"

# 条款样式的补充文本：让测试 PDF 的字数达到真实合同的量级，
# 从而稳定落在「原生文本充足」分支（阈值 PDF_MIN_TEXT_CHARACTERS=200）
CLAUSE_LINE = (
    "本合同由保险单及所附条款、投保单、声明、批注、批单共同构成，"
    "并载明保险责任与责任免除。"
)

PAGE_ONE_LINES = [PAGE_ONE_MARKER] + [CLAUSE_LINE] * 4
PAGE_TWO_LINES = [PAGE_TWO_MARKER] + [CLAUSE_LINE] * 4


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    """生成多页 PDF。

    pages 为「页 → 该页若干行文本」的二维列表；空列表/空串表示空白页（模拟扫描件）。
    """
    document = pymupdf.open()
    try:
        for lines in pages:
            page = document.new_page()
            y = 100
            for line in lines:
                if line:
                    page.insert_text((72, y), line, fontsize=12, fontname="china-s")
                y += 24
        document.save(str(path))
    finally:
        document.close()
    return path


@pytest.fixture()
def storage(tmp_path: Path) -> PolicyStorage:
    return PolicyStorage(base_dir=tmp_path / "uploads")


@pytest.fixture()
def parser_service(tmp_path: Path) -> DocumentParserService:
    return DocumentParserService(
        uploads_dir=tmp_path / "uploads",
        parsed_dir=tmp_path / "parsed",
    )


@pytest.fixture()
def client(
    storage: PolicyStorage, parser_service: DocumentParserService
) -> Iterator[TestClient]:
    """注入临时目录的测试客户端。"""
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_parser_service] = lambda: parser_service
    app.dependency_overrides[get_read_parser_service] = lambda: parser_service
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def upload_pdf(client: TestClient, path: Path, filename: str = "policy.pdf") -> str:
    """上传一个 PDF，返回 policy_id。"""
    response = client.post(
        UPLOAD_URL,
        files={"file": (filename, path.read_bytes(), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()["policy_id"]


# --------------------------------------------------------------------------
# 1. 有文本 PDF
# --------------------------------------------------------------------------


def test_parse_text_pdf_success(
    client: TestClient, tmp_path: Path, parser_service: DocumentParserService
) -> None:
    """有文本的 PDF：解析成功，页数/页码/文本/needs_ocr 均正确。"""
    pdf = make_pdf(tmp_path / "text.pdf", [PAGE_ONE_LINES, PAGE_TWO_LINES])
    policy_id = upload_pdf(client, pdf)

    response = client.post(f"/api/v1/policies/{policy_id}/parse")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["policy_id"] == policy_id
    assert body["status"] == "parsed"
    assert body["page_count"] == 2
    assert body["needs_ocr"] is False
    assert body["total_characters"] > 0

    # parsed.json 确实生成在约定位置
    parsed_file = parser_service.parsed_path(policy_id)
    assert parsed_file.is_file()
    assert parsed_file.parent.name == policy_id
    assert parsed_file.name == PARSED_FILENAME

    # 页码从 1 开始，顺序正确，文本非空
    data = json.loads(parsed_file.read_text(encoding="utf-8"))
    pages = data["pages"]
    assert [page["page_number"] for page in pages] == [1, 2]
    assert PAGE_ONE_MARKER in pages[0]["text"]
    assert PAGE_TWO_MARKER in pages[1]["text"]
    assert all(page["has_text"] for page in pages)
    assert all(page["character_count"] > 0 for page in pages)
    assert data["source_file"] == ORIGINAL_FILENAME
    assert data["total_characters"] == sum(
        page["character_count"] for page in pages
    )
    # 中文内容未被清洗规则破坏
    assert "保险期间为终身" in pages[0]["text"]
    assert "20年" in pages[1]["text"]


# --------------------------------------------------------------------------
# 2. 空白 / 扫描模拟 PDF
# --------------------------------------------------------------------------


def test_parse_blank_pdf_flags_needs_ocr(
    client: TestClient, tmp_path: Path, parser_service: DocumentParserService
) -> None:
    """空白页 PDF（模拟扫描件）：解析仍然成功，但 needs_ocr=true。"""
    pdf = make_pdf(tmp_path / "blank.pdf", [[], [], []])
    policy_id = upload_pdf(client, pdf)

    response = client.post(f"/api/v1/policies/{policy_id}/parse")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["page_count"] == 3
    assert body["total_characters"] == 0
    assert body["needs_ocr"] is True

    # 仍然生成 parsed.json，页码完整保留
    data = json.loads(parser_service.parsed_path(policy_id).read_text(encoding="utf-8"))
    assert [page["page_number"] for page in data["pages"]] == [1, 2, 3]
    assert all(page["has_text"] is False for page in data["pages"])
    assert all(page["text"] == "" for page in data["pages"])


def test_parse_partially_empty_pdf_flags_needs_ocr(
    client: TestClient, tmp_path: Path
) -> None:
    """大部分页面没有文本时（有文字页数占比过低），同样判定需要 OCR。"""
    pdf = make_pdf(tmp_path / "partial.pdf", [[PAGE_ONE_MARKER], [], [], [], []])
    policy_id = upload_pdf(client, pdf)

    response = client.post(f"/api/v1/policies/{policy_id}/parse")

    assert response.status_code == 200, response.text
    assert response.json()["page_count"] == 5
    assert response.json()["needs_ocr"] is True


# --------------------------------------------------------------------------
# 3. policy_id 不存在
# --------------------------------------------------------------------------


def test_parse_missing_policy_returns_404(client: TestClient) -> None:
    """解析不存在的保单返回 404。"""
    response = client.post(
        "/api/v1/policies/11111111-1111-4111-8111-111111111111/parse"
    )

    assert response.status_code == 404


# --------------------------------------------------------------------------
# 4. 假 PDF（扩展名 .pdf 但内容不是 %PDF-）
# --------------------------------------------------------------------------


def test_fake_pdf_rejected_on_upload(client: TestClient) -> None:
    """上传阶段即拒绝：扩展名 .pdf 但内容不是 PDF。"""
    response = client.post(
        UPLOAD_URL,
        files={"file": ("fake.pdf", b"PK\x03\x04 zip content", "application/pdf")},
    )

    assert response.status_code == 400
    assert "%PDF-" in response.json()["detail"]


# --------------------------------------------------------------------------
# 5. UTF-8 中文正确保存
# --------------------------------------------------------------------------


def test_parsed_json_utf8_chinese_preserved(
    client: TestClient, tmp_path: Path, parser_service: DocumentParserService
) -> None:
    """parsed.json 以 UTF-8 保存，中文不被转义。"""
    pdf = make_pdf(tmp_path / "cn.pdf", [PAGE_ONE_LINES, PAGE_TWO_LINES])
    policy_id = upload_pdf(client, pdf)
    client.post(f"/api/v1/policies/{policy_id}/parse")

    raw = parser_service.parsed_path(policy_id).read_bytes().decode("utf-8")

    assert PAGE_ONE_MARKER in raw, "中文应以原文形式保存，不应被转义"
    assert PAGE_TWO_MARKER in raw
    assert "\\u" not in raw, "不应出现 Unicode 转义序列"


# --------------------------------------------------------------------------
# 6. 不污染正式 data 目录
# --------------------------------------------------------------------------


def test_does_not_pollute_real_data_dirs(client: TestClient, tmp_path: Path) -> None:
    """上传与解析都落在临时目录，正式 data/uploads 与 data/parsed 不受影响。"""
    pdf = make_pdf(tmp_path / "isolated.pdf", [PAGE_ONE_LINES])
    policy_id = upload_pdf(client, pdf)
    client.post(f"/api/v1/policies/{policy_id}/parse")

    assert not (settings.uploads_dir / policy_id).exists()
    assert not (settings.parsed_dir / policy_id).exists()


# --------------------------------------------------------------------------
# 状态流转与文件安全
# --------------------------------------------------------------------------


def test_status_transitions_uploaded_to_parsed(client: TestClient, tmp_path: Path) -> None:
    """uploaded → parsed 状态流转正确。"""
    pdf = make_pdf(tmp_path / "flow.pdf", [PAGE_ONE_LINES, PAGE_TWO_LINES])
    policy_id = upload_pdf(client, pdf)

    assert client.get(f"/api/v1/policies/{policy_id}").json()["status"] == "uploaded"

    client.post(f"/api/v1/policies/{policy_id}/parse")

    assert client.get(f"/api/v1/policies/{policy_id}").json()["status"] == "parsed"


def test_status_needs_ocr_after_parsing_blank_pdf(
    client: TestClient, tmp_path: Path
) -> None:
    """空白 PDF 解析后状态为 needs_ocr。"""
    pdf = make_pdf(tmp_path / "flow_blank.pdf", [[]])
    policy_id = upload_pdf(client, pdf)

    client.post(f"/api/v1/policies/{policy_id}/parse")

    assert client.get(f"/api/v1/policies/{policy_id}").json()["status"] == "needs_ocr"


def test_parse_does_not_modify_original_pdf(
    client: TestClient, tmp_path: Path, storage: PolicyStorage
) -> None:
    """解析过程不改动 original.pdf。"""
    pdf = make_pdf(tmp_path / "orig.pdf", [PAGE_ONE_LINES])
    policy_id = upload_pdf(client, pdf)
    before = (storage.policy_dir(policy_id) / ORIGINAL_FILENAME).read_bytes()

    client.post(f"/api/v1/policies/{policy_id}/parse")

    after = (storage.policy_dir(policy_id) / ORIGINAL_FILENAME).read_bytes()
    assert before == after
