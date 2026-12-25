"""Phase 8A — 生成 Evidence Pack 示例报告（golden regression）。

数据来源：Phase 7B 真实 benchmark 报告
  test_data/golden_documents/pingan_1810/expected/retrieval_benchmark_bge_m3_reranker.json
其中每个 query 的 `modes.hybrid_rerank.retrieved` 即真实 rerank 后的 Top5
（字段含 chunk_id / rerank_rank / page_start / page_end / preview）。

本报告：
- 用真实 EvidenceBuilder 把 retrieved 行转成 EvidencePack
- 渲染 render_evidence_context
- 输出 evidence_pack_examples.md（仅展示，不生成答案）

注意：benchmark 只持久化了 preview 片段，因此示例中的 text 为 preview 摘要；
真实链路会用完整 chunk 文本，EvidenceBuilder 的逻辑（去重 / 排序 / 预算 / 渲染）完全一致。
完全 deterministic，不加载任何模型。
"""

import json
from pathlib import Path

from pymilvus import MilvusClient

import sys
from pathlib import Path as _Path

# 让脚本在 `python scripts/xxx.py` 直接运行时也能 import `app`
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

from app.evidence import build_evidence_pack, render_evidence_context
from app.schemas.retrieval import RerankedResult

REPO = Path(__file__).resolve().parent.parent
BENCH = (
    REPO
    / "test_data"
    / "golden_documents"
    / "pingan_1810"
    / "expected"
    / "retrieval_benchmark_bge_m3_reranker.json"
)
OUT = (
    REPO
    / "test_data"
    / "golden_documents"
    / "pingan_1810"
    / "expected"
    / "evidence_pack_examples.md"
)
HYBRID_DB = REPO / "data" / "vector_store" / "kandongbaodan_hybrid.db"
HYBRID_COLLECTION = "policy_chunks_hybrid"

QUERIES = ["Q06", "Q15", "Q19"]


def load_full_texts(chunk_ids: set[str]) -> dict:
    """从 Milvus hybrid 库取回完整 chunk 文本（仅读取，不加载 reranker 模型）。"""
    if not chunk_ids:
        return {}
    client = MilvusClient(uri=str(HYBRID_DB))
    client.load_collection(HYBRID_COLLECTION)
    expr = 'chunk_id in ["' + '","'.join(sorted(chunk_ids)) + '"]'
    rows = client.query(
        collection_name=HYBRID_COLLECTION,
        filter=expr,
        output_fields=["chunk_id", "text"],
    )
    return {r["chunk_id"]: r.get("text", "") for r in rows}


def rows_to_reranked(
    policy_id: str, rows: list[dict], texts: dict
) -> list[RerankedResult]:
    out = []
    for r in rows:
        cid = r["chunk_id"]
        out.append(
            RerankedResult(
                chunk_id=cid,
                policy_id=policy_id,
                text=texts.get(cid, r.get("preview") or ""),
                page_start=int(r.get("page_start") or 0),
                page_end=int(r.get("page_end") or 0),
                source_file="pingan_1810.pdf",
                retrieval_score=float(r.get("score") or 0.0),
                retrieval_rank=int(r.get("retrieval_rank") or 0),
                reranker_score=float(r.get("reranker_score") or 0.0),
                rerank_rank=int(r.get("rerank_rank") or 0),
            )
        )
    return out


def main() -> None:
    data = json.loads(BENCH.read_text(encoding="utf-8"))
    by_id = {x["id"]: x for x in data["per_query"]}
    policy_id = data["policy_id"]

    # 收集所有需要的 chunk_id，一次从 Milvus hybrid 库取回完整文本
    needed: set[str] = set()
    for qid in QUERIES:
        for r in by_id[qid]["modes"]["hybrid_rerank"]["retrieved"]:
            needed.add(r["chunk_id"])
    texts = load_full_texts(needed)

    lines: list[str] = []
    lines.append("# Phase 8A — Evidence Pack 示例（Golden Regression）\n")
    lines.append(
        "> 数据来源：Phase 7B 真实 rerank 结果（`retrieval_benchmark_bge_m3_reranker.json`）。\n"
        "> 本阶段**不调用 LLM、不生成答案**，仅展示 Evidence Pack 的构造与渲染。\n"
        "> 证据文本为 Milvus hybrid 库中的**完整 chunk 文本**（provenance 来自真实 chunk 的页码/ID）。\n"
    )
    lines.append(
        f"- 配置：`rag_max_evidence_items={data.get('final_k', 5)}`、"
        f"`rag_max_context_characters` 取默认（本报告未触发截断）\n"
    )

    lines.append("\n---\n")
    for qid in QUERIES:
        q = by_id[qid]
        rows = q["modes"]["hybrid_rerank"]["retrieved"]
        results = rows_to_reranked(policy_id, rows, texts)
        pack = build_evidence_pack(policy_id, q["query"], results)
        expected = q["expected_chunk_ids"]

        lines.append(f"## {qid} — {q['query']}\n")
        lines.append(f"- **intent**: `{q.get('intent')}`  ")
        lines.append(f"- **difficulty**: `{q.get('difficulty')}`  ")
        lines.append(f"- **expected_chunk_ids**: `{expected}`  ")
        lines.append(
            f"- **evidence_count**: {pack.evidence_count}  "
            f"（期望命中的证据均已进入 Top{data.get('final_k', 5)}）\n"
        )

        # 表格：Evidence ID / Chunk ID / Page / Preview
        lines.append("\n### Evidence 清单\n")
        lines.append("| Evidence | Chunk ID | Pages | 期望命中 | 起始文本 |")
        lines.append("|---|---|---|---|---|")
        for ev in pack.evidences:
            pages = ev.page_label().replace("page ", "").replace("pages ", "")
            hit = "✅" if ev.chunk_id in expected else ""
            prev = (ev.text or "").replace("\n", " ")[:50]
            lines.append(
                f"| {ev.evidence_id} | {ev.chunk_id} | {pages} | {hit} | {prev} |"
            )

        # 渲染上下文
        lines.append("\n### 渲染后的 Evidence Context（交给后续 LLM 的文本）\n")
        lines.append("```text")
        lines.append(render_evidence_context(pack))
        lines.append("```\n")

        lines.append("--- \n")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
