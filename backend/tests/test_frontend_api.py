"""Frontend-facing API contracts; all files and status data stay in tmp_path."""

from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from io import BytesIO
from fastapi.testclient import TestClient

from app.api import policies as policies_api
from app.api.policies import get_parser_service, get_storage
from app.config import Settings, settings
from app.main import app, cors_options
from app.schemas.document import PageText, ParsedDocument
from app.services.document_parser import DocumentParserService
from app.services.policy_ingestion import write_status
from app.services.policy_storage import ORIGINAL_FILENAME, PolicyStorage


def _pdf(label: str) -> bytes:
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 72), label)
        return document.tobytes()


def _png() -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), False)
    pixmap.clear_with(0xFF0000)
    return pixmap.tobytes("png")


def _image(format_name: str) -> bytes:
    output = BytesIO()
    Image.new("RGB", (10, 10), "red").save(output, format=format_name)
    return output.getvalue()


@pytest.fixture()
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, PolicyStorage]]:
    storage = PolicyStorage(base_dir=tmp_path / "uploads")
    parsed_dir = tmp_path / "parsed"
    monkeypatch.setattr(settings, "parsed_dir", parsed_dir)
    monkeypatch.setattr(settings, "auto_ingest_on_upload", False)
    app.dependency_overrides[get_storage] = lambda: storage
    app.dependency_overrides[get_parser_service] = lambda: DocumentParserService(
        uploads_dir=storage.base_dir, parsed_dir=parsed_dir
    )
    with TestClient(app) as client:
        yield client, storage
    app.dependency_overrides.clear()


def _batch(client: TestClient, attachments: list[tuple[str, bytes, str]]):
    return client.post(
        "/api/v1/policies/upload-batch",
        files=[("files", item) for item in attachments],
    )


def test_cors_development_and_production_contract(api) -> None:
    client, _ = api
    options = cors_options("development", "")
    assert options["allow_origin_regex"] is not None
    assert cors_options("production", "https://app.example.com")["allow_origins"] == [
        "https://app.example.com"
    ]
    assert cors_options("production", "")["allow_origin_regex"] is None
    with pytest.raises(ValueError):
        cors_options("production", "*")

    allowed = client.options(
        "/api/v1/policies",
        headers={
            "Origin": "http://127.0.0.1:54321",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:54321"
    blocked = client.options(
        "/api/v1/policies",
        headers={
            "Origin": "https://unknown.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert blocked.status_code == 400


def test_existing_cors_environment_name_is_used(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "https://app.example.com")
    configured = Settings(_env_file=None)
    assert configured.cors_allow_origins == "https://app.example.com"
    assert cors_options("production", configured.cors_allow_origins)["allow_origins"] == [
        "https://app.example.com"
    ]


def test_batch_merges_ordered_pdf_and_image_and_lists_metadata(api) -> None:
    client, storage = api
    response = _batch(
        client,
        [
            ("first.pdf", _pdf("FIRST"), "application/pdf"),
            ("middle.png", _png(), "image/png"),
            ("last.pdf", _pdf("LAST"), "application/pdf"),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["attachment_count"] == 3
    assert body["original_filename"] == "first.pdf"
    policy_id = body["policy_id"]
    original = storage.policy_dir(policy_id) / ORIGINAL_FILENAME
    with pymupdf.open(original) as document:
        assert document.page_count == 3
        assert "FIRST" in document[0].get_text()
        assert "LAST" in document[2].get_text()

    listing = client.get("/api/v1/policies")
    assert listing.status_code == 200
    item = listing.json()["policies"][0]
    assert item["policy_id"] == policy_id
    assert item["original_filename"] == "first.pdf"
    assert item["uploaded_at"]
    assert item["status"] == "uploaded"
    assert item["stage"] is None
    assert item["error"] is None

    pdf_response = client.get(f"/api/v1/policies/{policy_id}/document")
    assert pdf_response.status_code == 200
    assert pdf_response.headers["content-type"] == "application/pdf"
    assert pdf_response.content == original.read_bytes()


def test_list_includes_legacy_record_without_metadata(api) -> None:
    client, storage = api
    policy_id = "legacy_policy"
    directory = storage.policy_dir(policy_id)
    directory.mkdir(parents=True)
    (directory / ORIGINAL_FILENAME).write_bytes(_pdf("OLD"))
    # This legacy-format fixture has an explicit owner. Truly unowned files are
    # hidden, as verified separately in test_auth.py.
    from app.api.auth import get_auth_store, get_current_user

    auth_store = app.dependency_overrides[get_auth_store]()
    user = app.dependency_overrides[get_current_user]()
    auth_store.bind_policy(policy_id, user.id)
    items = client.get("/api/v1/policies").json()["policies"]
    assert items == [
        {
            "policy_id": policy_id,
            "original_filename": ORIGINAL_FILENAME,
            "insured_person": None,
            "uploaded_at": items[0]["uploaded_at"],
            "status": "uploaded",
            "stage": None,
            "error": None,
            "summary_info": {"status": "pending"},
            "payment_required": False,
        }
    ]


@pytest.mark.parametrize(
    ("filename", "format_name", "content_type"),
    [
        ("photo.jpg", "JPEG", "image/jpeg"),
        ("photo.jpeg", "JPEG", "image/jpeg"),
        ("photo.webp", "WEBP", "image/webp"),
    ],
)
def test_batch_supports_other_image_formats(api, filename, format_name, content_type) -> None:
    client, storage = api
    response = _batch(client, [(filename, _image(format_name), content_type)])
    assert response.status_code == 200, response.text
    original = storage.policy_dir(response.json()["policy_id"]) / ORIGINAL_FILENAME
    with pymupdf.open(original) as document:
        assert document.page_count == 1


def test_batch_rejects_invalid_or_too_many_and_cleans_up(api) -> None:
    client, storage = api
    bad_magic = _batch(client, [("fake.png", b"not an image", "image/png")])
    assert bad_magic.status_code == 400
    bad_type = _batch(client, [("fake.png", _png(), "application/pdf")])
    assert bad_type.status_code == 400
    malformed_pdf = _batch(client, [("broken.pdf", b"%PDF-broken", "application/pdf")])
    assert malformed_pdf.status_code == 400
    too_many = _batch(client, [(f"{index}.pdf", _pdf("x"), "application/pdf") for index in range(10)])
    assert too_many.status_code == 400
    assert not storage.base_dir.exists() or not list(storage.base_dir.iterdir())


def test_batch_checks_total_input_and_merged_output_limits(api) -> None:
    client, storage = api
    pdf = _pdf("A")
    storage.max_bytes = len(pdf) * 2 - 1
    too_large_total = _batch(
        client,
        [("one.pdf", pdf, "application/pdf"), ("two.pdf", pdf, "application/pdf")],
    )
    assert too_large_total.status_code == 413
    assert not list(storage.base_dir.iterdir())

    storage.max_bytes = 512
    too_large_input = _batch(client, [("one.pdf", _pdf("A"), "application/pdf")])
    assert too_large_input.status_code == 413
    assert not list(storage.base_dir.iterdir())

    png = _png()
    assert len(png) < 512
    too_large_output = _batch(client, [("one.png", png, "image/png")])
    assert too_large_output.status_code == 413
    assert not list(storage.base_dir.iterdir())


def test_document_text_waits_for_parse_and_returns_page_text(api, tmp_path: Path) -> None:
    client, storage = api
    policy_id = _batch(client, [("one.pdf", _pdf("TEXT"), "application/pdf")]).json()["policy_id"]
    pending = client.get(f"/api/v1/policies/{policy_id}/document-text")
    assert pending.status_code == 409

    parsed = ParsedDocument(
        policy_id=policy_id,
        page_count=1,
        total_characters=4,
        needs_ocr=False,
        pages=[PageText(page_number=1, text="TEXT", character_count=4, has_text=True)],
    )
    path = tmp_path / "parsed" / policy_id / "parsed.json"
    path.parent.mkdir(parents=True)
    path.write_text(parsed.model_dump_json(), encoding="utf-8")
    response = client.get(f"/api/v1/policies/{policy_id}/document-text")
    assert response.status_code == 200
    assert response.json() == {
        "policy_id": policy_id,
        "pages": [{"page_number": 1, "text": "TEXT", "layout_kind": "text", "display_blocks": [{"kind":"text","text":"TEXT"}]}],
        "page_count": 1,
    }


def test_retry_only_uploaded_or_failed_and_never_duplicates(api, monkeypatch) -> None:
    client, _ = api
    monkeypatch.setattr(policies_api, "_run_ingestion", lambda policy_id: write_status(policy_id, "ready", "ready"))
    policy_id = _batch(client, [("one.pdf", _pdf("RETRY"), "application/pdf")]).json()["policy_id"]
    write_status(policy_id, "failed", "index", "test failure")
    response = client.post(f"/api/v1/policies/{policy_id}/retry")
    assert response.status_code == 200
    assert response.json() == {
        "policy_id": policy_id,
        "status": "processing",
        "stage": "parse",
        "error": None,
    }
    assert client.post(f"/api/v1/policies/{policy_id}/retry").status_code == 409
    assert client.post("/api/v1/policies/no_such_policy/retry").status_code == 404


def test_status_requires_existing_policy_and_hides_internal_errors(api) -> None:
    client, _ = api
    assert client.get("/api/v1/policies/no_such_policy/status").status_code == 404

    policy_id = _batch(client, [("one.pdf", _pdf("STATUS"), "application/pdf")]).json()["policy_id"]
    write_status(policy_id, "failed", "index", "internal credential=secret")

    status = client.get(f"/api/v1/policies/{policy_id}/status")
    assert status.status_code == 200
    assert status.json()["status"] == "failed"
    assert status.json()["stage"] == "index"
    assert status.json()["error"] == "保单处理失败，请重试"
    assert "secret" not in status.text

    listing = client.get("/api/v1/policies")
    assert listing.status_code == 200
    assert listing.json()["policies"][0]["error"] == "保单处理失败，请重试"
    assert "secret" not in listing.text


def test_interrupted_processing_recovers_on_poll_and_can_retry(api, monkeypatch) -> None:
    client, _ = api
    policy_id = _batch(client, [("one.pdf", _pdf("STALE"), "application/pdf")]).json()["policy_id"]
    write_status(policy_id, "processing", "chunk")

    first_poll = client.get(f"/api/v1/policies/{policy_id}/status")
    assert first_poll.status_code == 200
    assert first_poll.json()["status"] == "failed"
    assert first_poll.json()["stage"] == "chunk"
    assert first_poll.json()["error"] == "保单处理失败，请重试"
    assert client.get("/api/v1/policies").json()["policies"][0]["status"] == "failed"

    def finish_retry(retry_id: str) -> None:
        assert retry_id in policies_api._active_ingestions
        write_status(retry_id, "ready", "ready")

    monkeypatch.setattr(policies_api, "_run_ingestion", finish_retry)
    retried = client.post(f"/api/v1/policies/{policy_id}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "processing"
    assert policy_id not in policies_api._active_ingestions
    assert client.get(f"/api/v1/policies/{policy_id}/status").json()["status"] == "ready"


def test_active_processing_rejects_delete_and_is_not_marked_stale(api) -> None:
    client, storage = api
    policy_id = _batch(client, [("one.pdf", _pdf("ACTIVE"), "application/pdf")]).json()["policy_id"]
    write_status(policy_id, "processing", "index")
    with policies_api._lifecycle_lock:
        policies_api._active_ingestions.add(policy_id)
    try:
        status = client.get(f"/api/v1/policies/{policy_id}/status")
        assert status.json()["status"] == "processing"
        assert client.post(f"/api/v1/policies/{policy_id}/retry").status_code == 409
        deletion = client.delete(f"/api/v1/policies/{policy_id}")
        assert deletion.status_code == 409
        assert storage.exists(policy_id)
    finally:
        with policies_api._lifecycle_lock:
            policies_api._active_ingestions.discard(policy_id)


def test_explicit_analysis_registers_background_job_after_upload(api, monkeypatch) -> None:
    client, _ = api
    monkeypatch.setattr(settings, "auto_ingest_on_upload", True)
    observed = []

    def fake_ingestion(policy_id: str) -> None:
        observed.append(policy_id in policies_api._active_ingestions)
        write_status(policy_id, "ready", "ready")

    monkeypatch.setattr(policies_api, "_run_ingestion", fake_ingestion)
    response = _batch(client, [("one.pdf", _pdf("UPLOAD"), "application/pdf")])
    assert response.status_code == 200
    policy_id = response.json()["policy_id"]
    assert observed == []
    assert client.post(f"/api/v1/policies/{policy_id}/analyze").status_code == 200
    assert observed == [True]
    assert policy_id not in policies_api._active_ingestions
    assert client.get(f"/api/v1/policies/{policy_id}/status").json()["status"] == "ready"
