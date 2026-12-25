"""Process-level regression for macOS Milvus Lite / BGE initialization order.

The native crash cannot be caught by pytest in-process, so the real path runs
only in an isolated subprocess behind the existing hybrid smoke gate.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest


def _run(code: str, tmp_path: Path, *, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for name in ("KMP_DUPLICATE_LIB_OK", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        env.pop(name, None)
    env.update({
        "DATA_DIR": str(tmp_path / "data"),
        "MILVUS_HYBRID_URI": str(tmp_path / "hybrid.db"),
        "RERANKER_PROVIDER": "local_bge",
        "HF_HUB_OFFLINE": "1",
    })
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )


@pytest.mark.parametrize("module", ["app.main", "scripts.radar_scan"])
def test_app_entrypoints_set_native_thread_defaults_early(tmp_path: Path, module: str) -> None:
    result = _run(
        f"import {module}; import os; print(os.getenv('KMP_DUPLICATE_LIB_OK'), "
        "os.getenv('OMP_NUM_THREADS'), os.getenv('MKL_NUM_THREADS'))",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr[-1000:]
    if sys.platform == "darwin" and platform.machine() == "arm64":
        assert result.stdout.strip().splitlines()[-1] == "TRUE 1 1"


def test_explicit_native_thread_settings_are_preserved(tmp_path: Path) -> None:
    result = _run(
        "import app.main; import os; print(os.getenv('OMP_NUM_THREADS'), os.getenv('MKL_NUM_THREADS'))",
        tmp_path,
        extra_env={"OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "3"},
    )
    assert result.returncode == 0, result.stderr[-1000:]
    assert result.stdout.strip().splitlines()[-1] == "2 3"


@pytest.mark.hybrid_smoke
def test_milvus_before_bge_works_without_manual_preload(tmp_path: Path) -> None:
    if os.getenv("KDBD_HYBRID_EMBEDDING_SMOKE") != "1":
        pytest.skip("requires KDBD_HYBRID_EMBEDDING_SMOKE=1 and cached BGE-M3 weights")
    code = """
from app.main import app
from app.vector_store.milvus_store import HybridMilvusStore
from app.services.retrieval_pipeline import build_retrieval_pipeline

store = HybridMilvusStore(collection_name='startup_compat')
store.ensure_collection()  # opens Milvus Lite before BGE-M3 is loaded
pipeline = build_retrieval_pipeline(milvus_store=store)
engine = pipeline.retriever.embedding_engine
embedded = engine.embed_documents(['恶性肿瘤属于重大疾病定义。'])
store.index_policy('synthetic', [{
    'chunk_id': 'synthetic-c00001', 'policy_id': 'synthetic',
    'source_file': 'synthetic.pdf', 'page_start': 1, 'page_end': 1,
    'text': '恶性肿瘤属于重大疾病定义。',
    'dense_vector': embedded.dense[0].tolist(),
    'sparse_vector': embedded.sparse[0],
}])
hits = pipeline.retrieve('synthetic', '恶性肿瘤重大疾病定义', mode='hybrid')
assert hits and hits[0].chunk_id == 'synthetic-c00001'
store.close()
print('startup_compat_ok')
"""
    result = _run(code, tmp_path)
    assert result.returncode == 0, result.stderr[-1500:]
    assert "startup_compat_ok" in result.stdout
