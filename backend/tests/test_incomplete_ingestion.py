from unittest.mock import Mock

from app.config import settings
from app.schemas.document import ParsedDocument, PageText
from app.services.policy_ingestion import PolicyIngestionService
from app.api.policies import _public_ingestion_status


def test_mixed_pdf_with_unread_image_never_becomes_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'parsed_dir', tmp_path)
    document = ParsedDocument(policy_id='p', page_count=2, total_characters=5, needs_ocr=True,
        pages=[PageText(page_number=1,text='原生文字',character_count=4,has_text=True),
            PageText(page_number=2,text='',character_count=0,has_text=False)])
    parser,chunker,indexer=Mock(),Mock(),Mock()
    parser.parse_policy.return_value=document
    state=PolicyIngestionService(parser,chunker,indexer).ingest('p')
    assert state['status']=='failed' and state['stage']=='parse'
    chunker.chunk_policy.assert_not_called()
    indexer.index_policy.assert_not_called()
    assert '部分页面未能识别' in _public_ingestion_status(state)['error']


def test_complete_ocr_document_can_reach_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'parsed_dir', tmp_path)
    parser,chunker,indexer=Mock(),Mock(),Mock()
    parser.parse_policy.return_value=ParsedDocument(policy_id='p',page_count=1,total_characters=4,needs_ocr=False,
        pages=[PageText(page_number=1,text='识别原文',character_count=4,has_text=True)])
    assert PolicyIngestionService(parser,chunker,indexer).ingest('p')['status']=='ready'
    indexer.index_policy.assert_called_once_with('p')
