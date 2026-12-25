"""Phase 6 retrieval benchmark 测试（门控）。

默认 pytest 跳过（不加载模型、不下载 BGE-M3）。
设 KDBD_EMBEDDING_SMOKE=1 时运行真实 benchmark：索引 golden 53 chunks，
对 Q01-Q24 检索并产出指标与报告文件，断言基本不变量。
"""

import json
import os

import pytest

SMOKE = os.environ.get("KDBD_EMBEDDING_SMOKE") == "1"

from scripts import benchmark_retrieval as bm  # noqa: E402


@pytest.mark.embedding_smoke
def test_benchmark_runs_and_writes_reports() -> None:
    if not SMOKE:
        pytest.skip("需要 KDBD_EMBEDDING_SMOKE=1 与可下载的 BAAI/bge-m3")

    stats = bm.run()

    assert stats["query_count"] == 24
    for key in ("hit1", "hit3", "hit5", "mrr", "recall5"):
        v = stats["overall"][key]
        assert 0.0 <= v <= 1.0, f"{key} 超出 [0,1]: {v}"

    # 索引进 Milvus 的实体数应与当前 chunk 数一致
    assert stats["entity_count"] == stats["total_chunks"]
    # DB 文件应已落盘
    assert stats["db_file_size_bytes"] > 0
    # 报告文件已生成
    assert bm.REPORT_JSON.is_file()
    assert bm.REPORT_MD.is_file()

    print("\nBENCHMARK overall:", json.dumps(stats["overall"], ensure_ascii=False))
    print("by_difficulty:", json.dumps(stats["by_difficulty"], ensure_ascii=False))
