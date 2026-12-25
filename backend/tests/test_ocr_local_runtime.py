"""Offline OCR selection and failure handling without loading real model weights."""
import io
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from app.ocr import ocr_engine
from app.ocr.ocr_engine import OcrUnavailableError, PaddleOcrEngine


def local_models(tmp_path):
    for name in ('PP-OCRv5_server_det', 'PP-OCRv5_server_rec'):
        folder = tmp_path / 'official_models' / name
        folder.mkdir(parents=True)
        for filename in ('inference.json', 'inference.pdiparams', 'inference.yml'):
            (folder / filename).write_bytes(b'test-only-model-file')
    return tmp_path


def test_local_v5_models_are_pinned_and_full_scan_work_is_bounded(tmp_path, monkeypatch):
    cache = local_models(tmp_path)
    monkeypatch.setenv('PADDLE_PDX_CACHE_HOME', str(cache))
    called = []
    def fake_paddle(**kwargs):
        called.append(kwargs)
        return object()
    monkeypatch.setitem(sys.modules, 'paddleocr', SimpleNamespace(PaddleOCR=fake_paddle))
    PaddleOcrEngine()
    options = called[0]
    assert options['ocr_version'] == 'PP-OCRv5'
    for role, name in [('detection', 'PP-OCRv5_server_det'), ('recognition', 'PP-OCRv5_server_rec')]:
        assert options[f'text_{role}_model_name'] == name
        assert Path(options[f'text_{role}_model_dir']) == cache / 'official_models' / name
    assert options['device'] == 'cpu' and options['cpu_threads'] == 1
    assert options['text_det_limit_type'] == 'max' and options['text_det_limit_side_len'] == 960
    assert not options['use_doc_orientation_classify'] and not options['use_doc_unwarping']
    assert not options['use_textline_orientation']


def test_missing_or_empty_local_weights_fail_before_sdk_can_download(tmp_path, monkeypatch):
    cache = local_models(tmp_path)
    (cache / 'official_models/PP-OCRv5_server_rec/inference.pdiparams').write_bytes(b'')
    monkeypatch.setenv('PADDLE_PDX_CACHE_HOME', str(cache))
    def forbidden(**kwargs):
        raise AssertionError('SDK must not initialize or download missing models')
    monkeypatch.setitem(sys.modules, 'paddleocr', SimpleNamespace(PaddleOCR=forbidden))
    with pytest.raises(OcrUnavailableError, match='本地 OCR 模型缺失'):
        PaddleOcrEngine()


def test_failed_initialization_is_not_permanently_cached(monkeypatch):
    attempts = []
    recovered = object()
    def initialize():
        attempts.append(True)
        if len(attempts) == 1:
            raise OcrUnavailableError('transient unavailable local model')
        return recovered
    monkeypatch.setattr(ocr_engine, '_ENGINE_CACHE', {})
    monkeypatch.setattr(ocr_engine, 'PaddleOcrEngine', initialize)
    assert ocr_engine.build_ocr_engine() is None
    assert ocr_engine.build_ocr_engine() is recovered
    assert ocr_engine.build_ocr_engine() is recovered
    assert len(attempts) == 2


def test_lazy_prediction_failure_is_reported_as_ocr_unavailable():
    engine = PaddleOcrEngine.__new__(PaddleOcrEngine)
    def lazy_failure(image):
        yield {'rec_texts': ['part of the page']}
        raise RuntimeError('isolated inference failure')
    engine._ocr = SimpleNamespace(predict=lazy_failure)
    image = io.BytesIO()
    Image.new('RGB', (32, 32), 'white').save(image, format='PNG')
    with pytest.raises(OcrUnavailableError, match='OCR 识别失败'):
        engine.recognize(image.getvalue())
