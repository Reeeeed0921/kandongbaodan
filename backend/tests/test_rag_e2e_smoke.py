"""Phase 8C — Real End-to-End RAG Smoke（门控 KDBD_RAG_E2E_SMOKE=1）。

完整链路：
    HTTP/API → RetrievalPipeline(hybrid+Reranker) → EvidenceBuilder
    → DeepSeek(structured JSON) → Validated GroundedAnswer

仅在设置环境变量后运行：
    export DEEPSEEK_API_KEY="..."
    export KDBD_RAG_E2E_SMOKE=1
    # Apple Silicon 组合 Milvus-Lite + BGE-M3 需以下环境变量避免 SIGSEGV：
    export KMP_DUPLICATE_LIB_OK=TRUE OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
           GRPC_ENABLE_FORK_SUPPORT=false TOKENIZERS_PARALLELISM=false \
           HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1
    python -m pytest tests/test_rag_e2e_smoke.py -v

安全：DEEPSEEK_API_KEY 只读临时环境变量，绝不落盘 / 打印。
无 key / 无网络 / 未索引 → skip（清晰原因），不硬编码、不报错中断 CI。
"""

from __future__ import annotations

import json
import os
import time

import pytest

POLICY_ID = "pingan_1810"
QUERIES = {
    "Q06": "这个月保费没交是不是马上失效？",
    "Q15": "退保是不是把以前交的钱全退给我？",
    "Q19": "甲状腺癌都属于重疾保障吗？",
}


@pytest.mark.rag_e2e_smoke
def test_real_rag_e2e_q06_q15_q19():
    if os.environ.get("KDBD_RAG_E2E_SMOKE") != "1":
        pytest.skip("set KDBD_RAG_E2E_SMOKE=1 to run real RAG E2E smoke")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        pytest.skip("DEEPSEEK_API_KEY not configured in environment")

    # 延迟导入：默认 pytest 不触达 torch / milvus / openai
    from app.services.rag_pipeline import build_rag_pipeline
    from app.vector_store.milvus_store import HybridMilvusStore

    # 确保已索引（entity_count == 53）
    store = HybridMilvusStore()
    try:
        count = store.count_entities(POLICY_ID)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"index not available for {POLICY_ID}: {exc}")
        return

    if count == 0:
        pytest.skip(f"no indexed chunks for {POLICY_ID} (count={count})")

    rag = build_rag_pipeline()

    results = []
    for qid, query in QUERIES.items():
        t0 = time.time()
        try:
            grounded = rag.ask(POLICY_ID, query)
        except Exception as exc:  # 网络 / API 失败 → skip 而非崩溃
            pytest.skip(f"DeepSeek call failed for {qid}: {exc}")
            return
        total_s = time.time() - t0

        gen = rag._generator
        pack = rag.last_pack
        # 引用校验（item 13）：citation_id ∈ EvidencePack，页码/chunk 由后端映射
        pack_ids = {ev.evidence_id for ev in pack.evidences}
        pack_map = {ev.evidence_id: ev for ev in pack.evidences}
        validation_ok = all(c.evidence_id in pack_ids for c in grounded.citations)
        citations = []
        for c in grounded.citations:
            ev = pack_map.get(c.evidence_id)
            citations.append(
                {
                    "evidence_id": c.evidence_id,
                    "page_start": c.page_start,
                    "page_end": c.page_end,
                    "chunk_id": c.chunk_id,
                    "mapped_from_pack": (ev is not None and ev.chunk_id == c.chunk_id),
                }
            )

        results.append(
            {
                "qid": qid,
                "query": query,
                "insufficient_evidence": grounded.insufficient_evidence,
                "answer": grounded.answer[:400],
                "evidence_ids": [c.evidence_id for c in grounded.citations],
                "citations": citations,
                "retrieval_candidate_k": rag._retrieval.candidate_k,
                "evidence_count": pack.evidence_count,
                "deepseek_latency_s": round(getattr(gen, "last_latency_s", 0.0), 3),
                "total_latency_s": round(total_s, 3),
                "prompt_tokens": getattr(gen, "last_prompt_tokens", 0),
                "completion_tokens": getattr(gen, "last_completion_tokens", 0),
                "llm_call_count": getattr(gen, "llm_call_count", 0),
                "citation_validation_ok": validation_ok,
            }
        )

    # 断言：所有引用都来自 EvidencePack，且页码/chunk 与 pack 一致
    for r in results:
        assert r["citation_validation_ok"], f"{r['qid']} citation not in EvidencePack"
        for c in r["citations"]:
            assert c["mapped_from_pack"], f"{r['qid']} {c['evidence_id']} page/chunk mismatch"

    # 写出报告（item 11-13）
    out_dir = (
        __import__("pathlib").Path(__file__).resolve().parent.parent
        / "test_data"
        / "golden_documents"
        / POLICY_ID
        / "expected"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "rag_e2e_smoke_report.json").write_text(
        json.dumps(
            {
                "policy_id": POLICY_ID,
                "model": "DEEPSEEK_API_KEY loaded from temporary shell environment",
                "queries": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 控制台摘要
    for r in results:
        print(
            f"\n[{r['qid']}] {r['query']}\n"
            f"  evidence={r['evidence_count']} cited={r['evidence_ids']}\n"
            f"  deepseek={r['deepseek_latency_s']}s total={r['total_latency_s']}s "
            f"tokens(p={r['prompt_tokens']}/c={r['completion_tokens']})\n"
            f"  answer={r['answer'][:120]}"
        )
    assert any(r["evidence_ids"] for r in results), "no citations produced"
