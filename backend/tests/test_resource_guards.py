"""Resource admission boundaries; no external OCR, payment or SMTP calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

from fastapi import BackgroundTasks, HTTPException, UploadFile
import pymupdf
import pytest

from app.config import settings
from app.parsers.pdf_parser import parse_pdf, render_page_png
from app.services import disk_email, disk_monitor, processing_slots
from app.services.document_parser import DocumentParserService, DocumentParseError
from app.services.pdf_limits import PdfPageLimitError
from app.services.policy_storage import PolicyStorage, PolicyStorageError


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for field, suffix in [('data_dir', 'data'), ('uploads_dir', 'uploads'),
                          ('parsed_dir', 'parsed'), ('vector_store_dir', 'vectors'),
                          ('summaries_dir', 'summaries')]:
        monkeypatch.setattr(settings, field, tmp_path / suffix)
    monkeypatch.setattr(settings, 'processing_max_concurrent', 2)
    monkeypatch.setattr(settings, 'pdf_max_pages', 2)
    monkeypatch.setattr(settings, 'disk_alert_email_to', '')


def pdf(pages):
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page().insert_text((30, 30), 'Test policy page')
        return doc.tobytes()


def upload(data, name='test.pdf'):
    return UploadFile(file=BytesIO(data), filename=name)


def capacity(monkeypatch, free_gb, total_gb=100):
    gib = 1024**3
    monkeypatch.setattr(disk_monitor.shutil, 'disk_usage', lambda _: SimpleNamespace(
        total=total_gb*gib, used=(total_gb-free_gb)*gib, free=free_gb*gib))


def test_concurrent_admission_is_atomic_and_releases():
    barrier = threading.Barrier(8)
    release = threading.Event()
    admitted = []
    rejected = []
    lock = threading.Lock()

    def contender(index):
        barrier.wait(timeout=10)
        try:
            slot = processing_slots.reserve_processing(str(index), str(index))
        except processing_slots.ProcessingBusy:
            with lock:
                rejected.append(index)
            return
        try:
            with lock:
                admitted.append(index)
            release.wait(timeout=10)
        finally:
            slot.release()

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(contender, i) for i in range(8)]
        # Every contender must reach a decision while admitted work is held.
        import time
        deadline = time.monotonic() + 10
        while len(admitted) + len(rejected) < 8 and time.monotonic() < deadline:
            release.wait(0.01)
        try:
            assert len(admitted) == 2
            assert len(rejected) == 6
        finally:
            release.set()
        for future in futures:
            future.result()
    with processing_slots.processing_slot('next', 'next'):
        pass


def test_account_document_and_exception_release():
    with processing_slots.processing_slot('owner', 'document'):
        with pytest.raises(processing_slots.ProcessingBusy):
            processing_slots.reserve_processing('owner', 'another')
        with pytest.raises(processing_slots.ProcessingBusy):
            processing_slots.reserve_processing('other', 'document')
        with processing_slots.processing_slot('other', 'another'):
            pass
        with pytest.raises(HTTPException) as error:
            with processing_slots.document_lock('document'):
                pass
        assert error.value.status_code == 409
    with pytest.raises(RuntimeError):
        with processing_slots.processing_slot('owner', 'document'):
            raise RuntimeError('test')
    assert not processing_slots.is_resource_processing('document')
    with processing_slots.processing_slot('owner', 'document'):
        pass


def test_worker_crash_releases_cross_process_slots(monkeypatch):
    monkeypatch.setattr(settings, 'processing_max_concurrent', 1)
    env = {**os.environ, 'DATA_DIR': str(settings.data_dir), 'PROCESSING_MAX_CONCURRENT': '1'}
    code = ('from app.services.processing_slots import reserve_processing; import time; '
            'slot=reserve_processing("child","document"); print("READY",flush=True); time.sleep(30)')
    child = subprocess.Popen([sys.executable, '-c', code], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             cwd=Path(__file__).resolve().parents[1])
    try:
        assert child.stdout.readline().strip() == 'READY'
        assert processing_slots.is_resource_processing('document')
        with pytest.raises(processing_slots.ProcessingBusy):
            processing_slots.reserve_processing('parent', 'different')
    finally:
        child.kill()
        child.wait(timeout=10)
        child.stdout.close()
    with processing_slots.processing_slot('parent', 'document'):
        pass


def test_pdf_limit_precedes_text_render_and_ocr(tmp_path, monkeypatch):
    source = settings.uploads_dir / 'policy' / 'original.pdf'
    source.parent.mkdir(parents=True)
    source.write_bytes(pdf(3))

    def forbidden(*args, **kwargs):
        raise AssertionError('Oversize PDFs must not render or extract text')

    monkeypatch.setattr(pymupdf.Page, 'get_text', forbidden)
    monkeypatch.setattr(pymupdf.Page, 'get_pixmap', forbidden)
    with pytest.raises(PdfPageLimitError):
        parse_pdf(source, 'policy', 10, .5)
    with pytest.raises(PdfPageLimitError):
        render_page_png(source, 1)
    service = DocumentParserService(ocr_engine=SimpleNamespace(recognize=forbidden))
    with pytest.raises(DocumentParseError) as error:
        service.parse_policy('policy')
    assert error.value.status_code == 413
    assert not settings.parsed_dir.exists()


@pytest.mark.parametrize('batch', [False, True])
def test_upload_page_limit_and_cleanup(batch):
    storage = PolicyStorage()
    with pytest.raises(PolicyStorageError) as error:
        if batch:
            asyncio.run(storage.save_batch('bad', [upload(pdf(2)), upload(pdf(1))]))
        else:
            asyncio.run(storage.save('bad', upload(pdf(3))))
    assert error.value.status_code == 413
    assert not storage.policy_dir('bad').exists()
    if batch:
        asyncio.run(storage.save_batch('ok', [upload(pdf(1)), upload(pdf(1))]))
    else:
        asyncio.run(storage.save('ok', upload(pdf(2))))
    with pymupdf.open(storage.policy_dir('ok') / 'original.pdf') as doc:
        assert doc.page_count == 2


def test_disk_severity_deduplicates_and_recovers(monkeypatch, caplog):
    capacity(monkeypatch, 19)
    now = [1800000000]
    monkeypatch.setattr(disk_monitor.time, 'time', lambda: now[0])
    assert disk_monitor.inspect_disk(settings.uploads_dir)['level'] == 'warning'
    disk_monitor.inspect_disk(settings.uploads_dir)
    assert caplog.text.count('disk_space_alert"') == 1
    now[0] += settings.disk_alert_repeat_seconds
    disk_monitor.inspect_disk(settings.uploads_dir)
    assert caplog.text.count('disk_space_alert"') == 2
    capacity(monkeypatch, 9)
    assert disk_monitor.inspect_disk(settings.uploads_dir)['level'] == 'critical'
    capacity(monkeypatch, 50)
    assert disk_monitor.inspect_disk(settings.uploads_dir)['level'] == 'healthy'
    assert 'disk_space_recovered' in caplog.text
    state = next((settings.data_dir / 'ops').glob('*.json'))
    assert state.stat().st_mode & 0o777 == 0o600
    assert json.loads(state.read_text())['pending_email']['event'] == 'recovered'


@pytest.mark.parametrize('batch', [False, True])
def test_critical_disk_blocks_upload_before_creating_policy(monkeypatch, batch):
    capacity(monkeypatch, 9)
    storage = PolicyStorage()
    with pytest.raises(disk_monitor.DiskSpaceLow):
        if batch:
            asyncio.run(storage.save_batch('blocked', [upload(pdf(1))]))
        else:
            asyncio.run(storage.save('blocked', upload(pdf(1))))
    assert not storage.base_dir.exists()


def test_free_space_and_write_reserve_independent_of_usage(monkeypatch):
    capacity(monkeypatch, .5, total_gb=1)
    with pytest.raises(disk_monitor.DiskSpaceLow):
        disk_monitor.require_disk_space(settings.parsed_dir)
    capacity(monkeypatch, 10.1)
    disk_monitor.require_disk_space(settings.parsed_dir)
    with pytest.raises(disk_monitor.DiskSpaceLow):
        disk_monitor.require_disk_space(settings.parsed_dir, reserve_bytes=1024**3)
    # Reservation checks must not cause alert/recovery flapping.
    state = next((settings.data_dir / 'ops').glob('*.json'))
    assert json.loads(state.read_text())['level'] == 'warning'


def test_disk_blocks_before_multipart_body_is_read(monkeypatch):
    from app.main import app
    from fastapi.testclient import TestClient
    capacity(monkeypatch, 9)
    consumed = []

    def body():
        consumed.append(True)
        yield b'not a multipart body'

    with TestClient(app) as client:
        response = client.post('/api/v1/policies/upload', content=body(),
                               headers={'Content-Type': 'multipart/form-data; boundary=test'})
    assert response.status_code == 503
    assert consumed == []


def test_busy_rejects_before_constructing_costly_dependency(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import policies
    from app.api.auth import get_current_user, require_policy_owner
    import uuid
    storage = PolicyStorage()
    policy_id = str(uuid.uuid4())
    asyncio.run(storage.save(policy_id, upload(pdf(1))))
    app = FastAPI()
    app.include_router(policies.router, prefix='/api/v1')
    user = SimpleNamespace(id='owner')
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_policy_owner] = lambda: user
    app.dependency_overrides[policies.get_storage] = lambda: storage

    def forbidden():
        raise AssertionError('OCR/parser dependencies must not construct when full')

    app.dependency_overrides[policies.get_parser_service] = forbidden
    with processing_slots.processing_slot('owner', 'another'):
        response = TestClient(app).post(f'/api/v1/policies/{policy_id}/parse')
    assert response.status_code == 429
    assert response.headers['retry-after'] == '30'


def test_scheduler_rejects_before_state_or_charge_and_releases_on_failure(monkeypatch):
    from app.api import policies
    from app.services.policy_ingestion import write_status, read_status
    storage = PolicyStorage()
    asyncio.run(storage.save('policy', upload(pdf(1))))
    write_status('policy', 'uploaded')
    user = SimpleNamespace(id='owner')
    charges = []
    monkeypatch.setattr(policies, '_mark_analysis_started', lambda *args: charges.append(1))
    monkeypatch.setattr(policies, '_run_ingestion', lambda _: (_ for _ in ()).throw(RuntimeError('failure')))
    with processing_slots.processing_slot('owner', 'other'):
        with pytest.raises(processing_slots.ProcessingBusy):
            policies._schedule_ingestion(BackgroundTasks(), 'policy', (user, None, storage))
    assert read_status('policy')['status'] == 'uploaded'
    assert charges == []
    tasks = BackgroundTasks()
    auth = SimpleNamespace(owns_policy=lambda *args: True)
    policies._schedule_ingestion(tasks, 'policy', (user, auth, storage))
    assert processing_slots.is_resource_processing('policy')
    # A second worker must not misclassify a locked live task as interrupted.
    policies._active_ingestions.discard('policy')
    assert policies._effective_ingestion_status('policy')['status'] == 'processing'
    with pytest.raises(RuntimeError):
        asyncio.run(tasks())
    assert charges == [1]
    assert not processing_slots.is_resource_processing('policy')
    with processing_slots.processing_slot('owner', 'other'):
        pass


def test_disk_email_retries_persistently_and_recovers(monkeypatch, caplog):
    monkeypatch.setattr(settings, 'disk_alert_email_to', 'owner@example.com')
    monkeypatch.setattr(settings, 'smtp_from', 'sender@example.com')
    monkeypatch.setattr(settings, 'smtp_host', 'smtp.example.com')
    now = [1800000000]
    monkeypatch.setattr(disk_email.time, 'time', lambda: now[0])
    capacity(monkeypatch, 19)
    disk_monitor.inspect_disk(settings.uploads_dir)
    sent = []

    def fail(_):
        raise RuntimeError('secret SMTP server response')

    monkeypatch.setattr(disk_email, 'send_disk_email', fail)
    disk_email.send_pending_emails()
    assert 'secret SMTP' not in caplog.text
    monkeypatch.setattr(disk_email, 'send_disk_email', lambda snapshot: sent.append(snapshot))
    disk_email.send_pending_emails()
    assert sent == []
    now[0] += 301
    disk_email.send_pending_emails()
    disk_email.send_pending_emails()
    assert len(sent) == 1 and sent[0]['level'] == 'warning'
    capacity(monkeypatch, 50)
    disk_monitor.inspect_disk(settings.uploads_dir)
    disk_email.send_pending_emails()
    assert len(sent) == 2 and sent[1]['event'] == 'recovered'


@pytest.mark.parametrize('security', ['ssl', 'starttls'])
def test_smtp_is_encrypted_and_no_policy_content(monkeypatch, security):
    monkeypatch.setattr(settings, 'smtp_security', security)
    monkeypatch.setattr(settings, 'smtp_host', 'smtp.example.com')
    monkeypatch.setattr(settings, 'smtp_from', 'sender@example.com')
    monkeypatch.setattr(settings, 'disk_alert_email_to', 'owner@example.com')
    events = []

    class SMTP:
        def __init__(self, *args, **kwargs):
            events.append(('connect', kwargs))
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ehlo(self):
            pass
        def starttls(self, **kwargs):
            events.append(('tls', kwargs))
        def send_message(self, message, **kwargs):
            events.append(('send', message.get_content()))
            return {}

    monkeypatch.setattr(disk_email.smtplib, 'SMTP_SSL', SMTP)
    monkeypatch.setattr(disk_email.smtplib, 'SMTP', SMTP)
    monkeypatch.setattr(settings, 'smtp_username', '')
    disk_email.send_disk_email({'level': 'warning', 'used_percent': 81, 'free_mb': 19000})
    assert ('tls' in [event[0] for event in events]) == (security == 'starttls')
    if security == 'ssl':
        assert events[0][1]['context'].verify_mode != 0
    assert '用户文件或保单内容' in events[-1][1]
