"""Offline regressions against unmodified, publicly published insurer PDFs.

Set ONLINE_POLICY_CORPUS to the download_samples.py output directory. These
fixtures are real external source documents, not generated insurance policies.
No test downloads from the internet or invokes a model.
"""
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

import pymupdf
from PIL import Image
import pytest
from fastapi.testclient import TestClient
from app.api.auth import get_auth_store
from app.api.policies import get_storage, get_parser_service
from app.main import app
from app.schemas.summary import SummaryCitation
from app.services.auth_store import AuthStore
from app.services.document_parser import DocumentParserService
from app.services.evidence_display import _Source
from app.services.pdf_layout import get_pdf_layout, apply_source_layout
from app.services.pdf_page_image import visual_clip, render_original_page
from app.services.policy_storage import PolicyStorage


CORPUS = Path(os.environ.get('ONLINE_POLICY_CORPUS', '__not_configured__'))
CASES = {
    'picc_liability': [13],
    'taikang_accident': [8],
    'cpic_outpatient': [14, 15],
    'taikang_annuity': [3, 4],  # page 4 table is missed by native find_tables
    'picc_accident': list(range(10, 20)),
    'fosun_maternity': [16],
}
pytestmark = pytest.mark.skipif(not (CORPUS/'samples.json').is_file(), reason='real public PDF corpus not configured')


@pytest.fixture(params=list(CASES))
def public_case(request):
    key = request.param
    manifest = json.loads((CORPUS/'samples.json').read_text(encoding='utf-8'))
    record = next(r for r in manifest if r['key'] == key)
    return key, CORPUS/'samples'/f'{key}.pdf', record


def test_real_embedded_and_annex_tables_use_native_layout(public_case):
    key, path, _ = public_case
    layouts = get_pdf_layout(path)
    assert all(layouts[p].original_layout for p in CASES[key])


def test_real_crops_retain_table_edges_all_conditions_and_original_pixels(public_case):
    key, path, record = public_case
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    assert before == record['sha256']
    with pymupdf.open(path) as doc:
        for info in record['pages']:
            page = doc[info['page']-1]
            crop = visual_clip(page)
            tolerance = crop + (-.1, -.1, .1, .1)
            for table in info['tables']:
                assert tolerance.contains(pymupdf.Rect(table['bbox'])), (key, info['page'], table)
            for block in page.get_text('dict')['blocks']:
                for line in block.get('lines', []):
                    text = ''.join(s['text'] for s in line['spans']).strip()
                    # Only an isolated physical page counter is dispensable.
                    if text and text != str(page.number+1):
                        assert tolerance.contains(pymupdf.Rect(line['bbox'])), (key, info['page'], text)
        for pno in CASES[key]:
            page = doc[pno-1];crop = visual_clip(page)
            scale = min(3, 2200/max(crop.width, crop.height))
            expected = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),clip=crop,colorspace=pymupdf.csRGB,alpha=False)
            actual = Image.open(BytesIO(render_original_page(path,pno,focus_visual=True)))
            assert actual.tobytes() == expected.samples
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_real_existing_parse_api_and_citation_share_layout_without_reparsing(public_case,tmp_path,monkeypatch):
    from app.config import settings
    key, path, _ = public_case
    monkeypatch.setattr(settings,'auth_mock_enabled',True)
    monkeypatch.setattr(settings,'app_env','test')
    storage = PolicyStorage(tmp_path/'uploads')
    parser = DocumentParserService(tmp_path/'uploads',tmp_path/'parsed')
    auth = AuthStore(tmp_path/'auth.sqlite3');token,user = auth.create_mock_session()
    pid = str(uuid.uuid4());auth.bind_policy(pid,user.id)
    folder = storage.policy_dir(pid);folder.mkdir(parents=True)
    shutil.copy2(path,folder/'original.pdf')
    document = parser.parse_policy(pid)
    parsed_bytes = parser.parsed_path(pid).read_bytes()
    source = _Source(document)
    layouts = get_pdf_layout(folder/'original.pdf')
    pno = CASES[key][-1]
    page = document.pages[pno-1]
    citation = SummaryCitation(evidence_id='E1',chunk_id='real-source',page_start=pno,page_end=pno,
        text=page.text,excerpt=page.text)
    source.enrich(citation);apply_source_layout(citation,layouts)
    assert citation.source_passages
    assert any(p.original_layout for p in citation.source_passages if p.page_start == pno)
    old = dict(app.dependency_overrides)
    app.dependency_overrides[get_auth_store] = lambda:auth
    app.dependency_overrides[get_storage] = lambda:storage
    app.dependency_overrides[get_parser_service] = lambda:parser
    try:
        with TestClient(app) as client:
            headers = {'Authorization':f'Bearer {token}'}
            url = f'/api/v1/policies/{pid}/document-text'
            assert client.get(url).status_code == 401
            result = client.get(url,headers=headers)
            assert result.status_code == 200
            assert all(p['layout_kind'] != 'text' for p in result.json()['pages'] if p['page_number'] in CASES[key])
            image = client.get(f'/api/v1/policies/{pid}/document-pages/{pno}/image?focus_visual=true',headers=headers)
            assert image.status_code == 200 and 'no-store' in image.headers['cache-control']
            assert image.content == render_original_page(path,pno,focus_visual=True)
    finally:
        app.dependency_overrides.clear();app.dependency_overrides.update(old)
    assert parser.parsed_path(pid).read_bytes() == parsed_bytes


def test_real_cpic_blank_separators_keep_page_numbers_and_do_not_block_ingestion(tmp_path,monkeypatch):
    from unittest.mock import Mock
    from app.config import settings
    from app.services.policy_ingestion import PolicyIngestionService
    from app.services.pdf_layout import confirmed_blank_page
    storage = PolicyStorage(tmp_path/'uploads')
    parser = DocumentParserService(tmp_path/'uploads',tmp_path/'parsed')
    pid = str(uuid.uuid4());folder = storage.policy_dir(pid);folder.mkdir(parents=True)
    path = CORPUS/'samples/cpic_outpatient.pdf'
    shutil.copy2(path,folder/'original.pdf')
    document = parser.parse_policy(pid)
    assert [p.page_number for p in document.pages] == list(range(1,16))
    assert [p.page_number for p in document.pages if p.is_blank] == [2]
    assert not document.needs_ocr
    assert not _Source(document).incomplete
    with pymupdf.open(path) as pdf:
        assert confirmed_blank_page(pdf[1]) and not confirmed_blank_page(pdf[12])
        assert not confirmed_blank_page(pdf[13]) and not confirmed_blank_page(pdf[14])
    monkeypatch.setattr(settings,'parsed_dir',tmp_path/'parsed')
    chunker,indexer = Mock(),Mock()
    assert PolicyIngestionService(parser,chunker,indexer).ingest(pid)['status'] == 'ready'
    indexer.index_policy.assert_called_once_with(pid)
