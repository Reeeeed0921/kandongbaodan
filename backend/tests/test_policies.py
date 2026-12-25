"""保单上传与状态查询接口测试。

所有文件都写入 pytest 的 tmp_path 临时目录（通过依赖注入替换 base_dir），
不会污染正式的 data/uploads。
"""

import uuid
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.policies import get_storage
from app.config import settings
from app.main import app
from app.services.policy_storage import METADATA_FILENAME, ORIGINAL_FILENAME, PolicyStorage

# 最小可用的 PDF 字节内容（本阶段不解析内容，只需满足类型与体积校验）
MINIMAL_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

UPLOAD_URL = "/api/v1/policies/upload"


@pytest.fixture()
def storage(tmp_path: Path) -> PolicyStorage:
    """指向临时目录的存储服务。"""
    return PolicyStorage(base_dir=tmp_path / "uploads")


@pytest.fixture()
def client(storage: PolicyStorage) -> Iterator[TestClient]:
    """注入临时存储的测试客户端。"""
    app.dependency_overrides[get_storage] = lambda: storage
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def small_limit_client(tmp_path: Path) -> Iterator[tuple[TestClient, PolicyStorage]]:
    """体积上限被压缩到 1KB 的测试客户端，用于验证 413（避免测试里造 30MB 文件）。"""
    limited = PolicyStorage(base_dir=tmp_path / "uploads", max_bytes=1024)
    app.dependency_overrides[get_storage] = lambda: limited
    with TestClient(app) as test_client:
        yield test_client, limited
    app.dependency_overrides.clear()


def _upload(client: TestClient, filename: str, content: bytes, content_type: str):
    return client.post(
        UPLOAD_URL,
        files={"file": (filename, content, content_type)},
    )


def test_upload_pdf_success(client: TestClient, storage: PolicyStorage) -> None:
    """正常 PDF 上传：返回 200 与 policy_id，文件按约定结构落盘。"""
    response = _upload(client, "我的保单.pdf", MINIMAL_PDF, "application/pdf")

    assert response.status_code == 200
    body = response.json()

    policy_id = body["policy_id"]
    assert uuid.UUID(policy_id).version == 4, "policy_id 应为 UUID4"
    assert body["original_filename"] == "我的保单.pdf"
    assert body["content_type"] == "application/pdf"
    assert body["size_bytes"] == len(MINIMAL_PDF)
    assert body["status"] == "uploaded"

    # 磁盘结构：<base>/<policy_id>/original.pdf
    saved = storage.policy_dir(policy_id) / ORIGINAL_FILENAME
    assert saved.is_file(), "文件未保存到预期路径"
    assert saved.read_bytes() == MINIMAL_PDF
    assert {p.name for p in saved.parent.iterdir()} == {ORIGINAL_FILENAME, METADATA_FILENAME}


def test_upload_generates_unique_ids(client: TestClient) -> None:
    """多次上传生成互不相同的 policy_id，且不使用原始文件名作为 ID。"""
    first = _upload(client, "a.pdf", MINIMAL_PDF, "application/pdf").json()
    second = _upload(client, "a.pdf", MINIMAL_PDF, "application/pdf").json()

    assert first["policy_id"] != second["policy_id"]
    for body in (first, second):
        assert body["policy_id"] != "a.pdf"


def test_upload_empty_pdf_returns_400(client: TestClient, storage: PolicyStorage) -> None:
    """空文件返回 400，且不留残目录。"""
    response = _upload(client, "empty.pdf", b"", "application/pdf")

    assert response.status_code == 400
    assert "空" in response.json()["detail"]
    assert not storage.base_dir.exists() or not any(storage.base_dir.iterdir())


def test_upload_non_pdf_extension_returns_400(client: TestClient) -> None:
    """非 PDF 扩展名返回 400。"""
    response = _upload(client, "photo.png", b"\x89PNG\r\n", "image/png")

    assert response.status_code == 400
    assert "PDF" in response.json()["detail"]


def test_upload_wrong_content_type_returns_400(client: TestClient) -> None:
    """扩展名是 .pdf 但 Content-Type 不合理时返回 400。"""
    response = _upload(client, "fake.pdf", MINIMAL_PDF, "image/png")

    assert response.status_code == 400
    assert "不支持" in response.json()["detail"]


def test_upload_fake_pdf_header_returns_400(
    client: TestClient, storage: PolicyStorage
) -> None:
    """扩展名与 Content-Type 都合法，但文件头不是 %PDF- 时返回 400，且不留残目录。"""
    response = _upload(client, "fake.pdf", b"PK\x03\x04 not a pdf", "application/pdf")

    assert response.status_code == 400
    assert "%PDF-" in response.json()["detail"]
    assert not storage.base_dir.exists() or not any(storage.base_dir.iterdir())


def test_upload_oversize_returns_413(
    small_limit_client: tuple[TestClient, PolicyStorage],
) -> None:
    """超过体积上限返回 413，并清理掉半截文件。

    内容需以 %PDF- 开头，才能确保触发的是体积校验而不是文件头校验。
    """
    limited_client, storage = small_limit_client
    response = _upload(
        limited_client, "big.pdf", b"%PDF-1.4\n" + b"x" * 2048, "application/pdf"
    )

    assert response.status_code == 413
    assert not any(storage.base_dir.iterdir()), "超限文件应被清理，不留残留"


def test_get_existing_policy_returns_200(client: TestClient) -> None:
    """上传后按 policy_id 查询应返回 200 与 uploaded 状态。"""
    policy_id = _upload(client, "p.pdf", MINIMAL_PDF, "application/pdf").json()["policy_id"]

    response = client.get(f"/api/v1/policies/{policy_id}")

    assert response.status_code == 200
    assert response.json() == {"policy_id": policy_id, "status": "uploaded", "payment_required": False}


def test_get_missing_policy_returns_404(client: TestClient) -> None:
    """不存在的 policy_id 返回 404。"""
    missing = str(uuid.uuid4())

    response = client.get(f"/api/v1/policies/{missing}")

    assert response.status_code == 404


def test_get_invalid_policy_id_returns_404(client: TestClient) -> None:
    """非法 policy_id（含路径穿越尝试）返回 404。"""
    response = client.get("/api/v1/policies/not-a-valid-uuid")

    assert response.status_code == 404


def test_upload_does_not_pollute_real_uploads_dir(client: TestClient) -> None:
    """测试写入的是临时目录，正式 data/uploads 不应出现该文件。"""
    policy_id = _upload(client, "isolated.pdf", MINIMAL_PDF, "application/pdf").json()[
        "policy_id"
    ]

    assert not (settings.uploads_dir / policy_id).exists()
