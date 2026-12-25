"""OCR 兜底编排测试。

业务层测试全部使用 mock 的 OCR 引擎（FakeOcrEngine），不依赖任何真实模型下载，
保证普通 pytest 运行快速、离线、可复现。

真实 PaddleOCR 识别能力由独立的 smoke 测试覆盖（见文件底部），
该测试当且仅当设置了环境变量 KDBD_OCR_SMOKE=1 且 paddleocr 可导入时才运行，
避免把数百 MB 模型下载塞进常规测试。
"""

import json
import os
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_parser_service, get_read_parser_service, get_storage
from app.config import settings
from app.main import app
from app.ocr.ocr_engine import OcrEngine
from app.services.document_parser import PARSED_FILENAME, DocumentParserService
from app.services.policy_storage import ORIGINAL_FILENAME, PolicyStorage

UPLOAD_URL = "/api/v1/policies/upload"

PAGE_ONE_MARKER = "保险期间为终身"
PAGE_TWO_MARKER = "保险费交费期间为20年"
CLAUSE_LINE = (
    "本合同由保险单及所附条款、投保单、声明、批注、批单共同构成，"
    "并载明保险责任与责任免除。"
)
PAGE_ONE_LINES = [PAGE_ONE_MARKER] + [CLAUSE_LINE] * 4
PAGE_TWO_LINES = [PAGE_TWO_MARKER] + [CLAUSE_LINE] * 4

OCR_FAKE_TEXT = "OCR识别扫描页内容"
OCR_FAKE_TEXT_PAGE2 = "OCR识别第二页扫描内容"


def make_pdf(path: Path, pages: list[list[str]]) -> Path:
    """生成多页 PDF；空列表表示空白页（模拟扫描件）。"""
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


class FakeOcrEngine(OcrEngine):
    """可预测的 mock 引擎：每次识别都返回固定文本，便于断言合并结果。"""

    def __init__(self, text: str = OCR_FAKE_TEXT) -> None:
        self.text = text

    def recognize(self, image_bytes: bytes) -> str:
        return self.text


class EmptyOcrEngine(OcrEngine):
    """模拟 OCR 引擎运行正常但一页字都识别不出来。"""

    def recognize(self, image_bytes: bytes) -> str:
        return ""


class FailingOcrEngine(OcrEngine):
    """模拟 OCR 引擎抛异常（模型缺失 / 推理崩溃）。"""

    def recognize(self, image_bytes: bytes) -> str:
        raise RuntimeError("mock OCR 引擎崩溃")


@pytest.fixture()
def storage(tmp_path: Path) -> PolicyStorage:
    return PolicyStorage(base_dir=tmp_path / "uploads")


@pytest.fixture()
def parser_service(tmp_path: Path, ocr_engine: OcrEngine | None) -> DocumentParserService:
    return DocumentParserService(
        uploads_dir=tmp_path / "uploads",
        parsed_dir=tmp_path / "parsed",
        ocr_engine=ocr_engine,
    )


@pytest.fixture()
def ocr_engine() -> OcrEngine | None:
    """默认业务测试使用可预测的 mock 引擎。"""
    return FakeOcrEngine()


@pytest.fixture()
def client(
    storage: PolicyStorage, parser_service: DocumentParserService
) -> TestClient:
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_parser_service] = lambda: parser_service
    app.dependency_overrides[get_read_parser_service] = lambda: parser_service
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def upload_pdf(client: TestClient, path: Path, filename: str = "policy.pdf") -> str:
    response = client.post(
        UPLOAD_URL,
        files={"file": (filename, path.read_bytes(), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()["policy_id"]


def upload_pdf_helper(storage: PolicyStorage, pdf: Path) -> str:
    """测试辅助：直接落盘一个保单 PDF，返回 policy_id（绕过 HTTP）。"""
    import uuid

    policy_id = uuid.uuid4().hex
    target = storage.policy_dir(policy_id)
    target.mkdir(parents=True, exist_ok=True)
    (target / ORIGINAL_FILENAME).write_bytes(pdf.read_bytes())
    return policy_id


# --------------------------------------------------------------------------
# A. 完全原生文本 PDF：不应触发 OCR
# --------------------------------------------------------------------------


def test_native_pdf_does_not_trigger_ocr(
    tmp_path: Path, storage: PolicyStorage
) -> None:
    """无 OCR 引擎时，原生文本 PDF 解析结果不含任何 OCR 文本，且 needs_ocr=False。"""
    parser = DocumentParserService(
        uploads_dir=tmp_path / "uploads",
        parsed_dir=tmp_path / "parsed",
        ocr_engine=None,
    )
    pdf = make_pdf(tmp_path / "text.pdf", [PAGE_ONE_LINES, PAGE_TWO_LINES])
    policy_id = upload_pdf_helper(storage, pdf)

    document = parser.parse_policy(policy_id)

    assert document.needs_ocr is False
    assert PAGE_ONE_MARKER in document.pages[0].text
    assert PAGE_TWO_MARKER in document.pages[1].text
    # 文本来自原生层，不是 mock OCR 的固定串
    assert OCR_FAKE_TEXT not in document.pages[0].text


# --------------------------------------------------------------------------
# B. 完全扫描 PDF：OCR 所有缺字页
# --------------------------------------------------------------------------


def test_fully_scanned_pdf_uses_ocr(
    tmp_path: Path, parser_service: DocumentParserService
) -> None:
    """全扫描 PDF（3 页空白）：OCR 全部 3 页，拼出文本，needs_ocr 变 False。"""
    pdf = make_pdf(tmp_path / "scan.pdf", [[], [], []])
    policy_id = upload_pdf_helper(_storage_of(parser_service), pdf)

    document = parser_service.parse_policy(policy_id)

    assert document.page_count == 3
    assert all(page.has_text for page in document.pages)
    assert all(OCR_FAKE_TEXT in page.text for page in document.pages)
    assert document.total_characters > 0
    assert document.needs_ocr is False


# --------------------------------------------------------------------------
# C. 混合 PDF：仅 OCR 缺字页，保留原生页与页码顺序
# --------------------------------------------------------------------------


def test_mixed_pdf_ocr_only_missing_pages(
    tmp_path: Path, parser_service: DocumentParserService
) -> None:
    """混合 PDF：page1 原生 / page2 扫描 / page3 原生。

    page2 走 OCR，page1、page3 保持原生文本；页码顺序 [1,2,3] 不变。
    """
    pdf = make_pdf(
        tmp_path / "mixed.pdf",
        [PAGE_ONE_LINES, [], PAGE_TWO_LINES],
    )
    policy_id = upload_pdf_helper(_storage_of(parser_service), pdf)

    document = parser_service.parse_policy(policy_id)

    pages = document.pages
    assert [p.page_number for p in pages] == [1, 2, 3]
    # page1 / page3 保持原生
    assert PAGE_ONE_MARKER in pages[0].text
    assert PAGE_TWO_MARKER in pages[2].text
    assert pages[0].has_text and pages[2].has_text
    # page2 由 OCR 补齐
    assert OCR_FAKE_TEXT in pages[1].text
    assert pages[1].has_text
    assert document.needs_ocr is False


# --------------------------------------------------------------------------
# 通过 API 跑通 upload → parse → GET（混合场景，mock OCR）
# --------------------------------------------------------------------------


def test_api_mixed_flow_with_ocr(
    client: TestClient, tmp_path: Path, parser_service: DocumentParserService
) -> None:
    pdf = make_pdf(tmp_path / "mixed_api.pdf", [PAGE_ONE_LINES, [], PAGE_TWO_LINES])
    policy_id = upload_pdf(client, pdf)

    assert client.get(f"/api/v1/policies/{policy_id}").json()["status"] == "uploaded"

    parse_resp = client.post(f"/api/v1/policies/{policy_id}/parse")
    assert parse_resp.status_code == 200, parse_resp.text
    body = parse_resp.json()
    assert body["needs_ocr"] is False
    assert body["page_count"] == 3

    assert client.get(f"/api/v1/policies/{policy_id}").json()["status"] == "parsed"

    data = json.loads(parser_service.parsed_path(policy_id).read_text(encoding="utf-8"))
    assert [p["page_number"] for p in data["pages"]] == [1, 2, 3]
    assert OCR_FAKE_TEXT in data["pages"][1]["text"]


# --------------------------------------------------------------------------
# 页码 / 顺序 / original 不变 / UTF-8
# --------------------------------------------------------------------------


def test_ocr_preserves_page_order_and_original_untouched(
    tmp_path: Path, parser_service: DocumentParserService, storage: PolicyStorage
) -> None:
    pdf = make_pdf(tmp_path / "order.pdf", [[], PAGE_ONE_LINES, []])
    policy_id = upload_pdf_helper(storage, pdf)
    before = (storage.policy_dir(policy_id) / ORIGINAL_FILENAME).read_bytes()

    document = parser_service.parse_policy(policy_id)

    # 仅中间页有原生字，首尾两页 OCR；顺序不变
    assert [p.page_number for p in document.pages] == [1, 2, 3]
    assert document.pages[0].has_text and document.pages[2].has_text
    assert OCR_FAKE_TEXT in document.pages[0].text

    after = (storage.policy_dir(policy_id) / ORIGINAL_FILENAME).read_bytes()
    assert before == after


def test_ocr_output_utf8_chinese(
    tmp_path: Path, parser_service: DocumentParserService
) -> None:
    pdf = make_pdf(tmp_path / "utf8.pdf", [[], []])
    policy_id = upload_pdf_helper(_storage_of(parser_service), pdf)
    parser_service.parse_policy(policy_id)

    raw = parser_service.parsed_path(policy_id).read_bytes().decode("utf-8")
    assert OCR_FAKE_TEXT in raw
    assert "\\u" not in raw


# --------------------------------------------------------------------------
# OCR 空结果：引擎正常但识别不到文字 → 保留 needs_ocr 状态，不伪装
# --------------------------------------------------------------------------


def test_ocr_empty_result_keeps_needs_ocr(
    tmp_path: Path, storage: PolicyStorage
) -> None:
    parser = DocumentParserService(
        uploads_dir=tmp_path / "uploads",
        parsed_dir=tmp_path / "parsed",
        ocr_engine=EmptyOcrEngine(),
    )
    pdf = make_pdf(tmp_path / "empty_ocr.pdf", [[], []])
    policy_id = upload_pdf_helper(_storage_of(parser), pdf)

    document = parser.parse_policy(policy_id)

    assert document.total_characters == 0
    assert document.needs_ocr is True  # 明确仍缺文字，不伪装成 parsed


# --------------------------------------------------------------------------
# OCR 异常：单页引擎崩溃 → 降级，整份解析不中断
# --------------------------------------------------------------------------


def test_ocr_exception_degrades_gracefully(
    tmp_path: Path, storage: PolicyStorage
) -> None:
    parser = DocumentParserService(
        uploads_dir=tmp_path / "uploads",
        parsed_dir=tmp_path / "parsed",
        ocr_engine=FailingOcrEngine(),
    )
    pdf = make_pdf(tmp_path / "fail_ocr.pdf", [[], [PAGE_ONE_MARKER]])
    # Visible non-text content is an unread OCR page, not a blank separator.
    with pymupdf.open(pdf) as source:
        source[0].draw_rect((40,40,180,80),fill=(0,0,0))
        source.saveIncr()
    policy_id = upload_pdf_helper(_storage_of(parser), pdf)

    # 不应抛未捕获异常
    document = parser.parse_policy(policy_id)

    # page2 原生有字；page1 OCR 崩溃被降级为空，整体仍缺文字
    assert document.pages[1].has_text
    assert document.pages[0].has_text is False
    assert document.needs_ocr is True


# --------------------------------------------------------------------------
# policy 不存在 → 404（即使注入 OCR 引擎）
# --------------------------------------------------------------------------


def test_ocr_parse_missing_policy_404(client: TestClient) -> None:
    response = client.post(
        "/api/v1/policies/11111111-1111-4111-8111-111111111111/parse"
    )
    assert response.status_code == 404


# --------------------------------------------------------------------------
# 不污染正式 data 目录
# --------------------------------------------------------------------------


def test_ocr_does_not_pollute_real_data(client: TestClient, tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "isolated.pdf", [[], PAGE_ONE_LINES])
    policy_id = upload_pdf(client, pdf)
    client.post(f"/api/v1/policies/{policy_id}/parse")

    assert not (settings.uploads_dir / policy_id).exists()
    assert not (settings.parsed_dir / policy_id).exists()


def _storage_of(parser: DocumentParserService) -> PolicyStorage:
    """从解析服务推断 storage（测试辅助）。"""
    return PolicyStorage(base_dir=parser.uploads_dir)


# --------------------------------------------------------------------------
# 真实 PaddleOCR smoke 测试（默认跳过，需显式开启）
# --------------------------------------------------------------------------


@pytest.mark.ocr_smoke
def test_real_paddle_ocr_smoke() -> None:
    """真实引擎端到端：渲染含中文的页面 → OCR → 应识别出中文。

    需要 KDBD_OCR_SMOKE=1 且 paddleocr 可导入（首次会下载模型，依赖网络）。
    """
    # 先按环境变量门控跳过，避免在不需要真实 OCR 的默认 pytest 中提前 import paddleocr
    # （paddlepaddle 的 C 扩展在已加载 numpy2 系其他扩展的进程内偶发 abort）。
    if not os.environ.get("KDBD_OCR_SMOKE"):
        pytest.skip("未设置 KDBD_OCR_SMOKE=1，跳过真实 OCR 模型下载")
    pytest.importorskip("paddleocr")

    from app.ocr.ocr_engine import PaddleOcrEngine, build_ocr_engine

    engine = build_ocr_engine(enabled=True, kind="paddle")
    assert engine is not None, "paddleocr 已安装但引擎构建失败"

    # 用 PyMuPDF 画一页中文，再渲染成 PNG 交给真实引擎
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 120), "保险期间为终身", fontsize=14, fontname="china-s")
    png = page.get_pixmap(dpi=200).tobytes("png")
    doc.close()

    text = engine.recognize(png)
    assert "保险期间为终身" in text, f"真实 OCR 未识别到预期中文：{text!r}"
