"""Phase 6 Retrieval Benchmark（BGE-M3 + Milvus Lite）。

针对 golden document ``pingan_1810``（当前 53 chunks，chunk_size=800/overlap=120）
运行 24 条真实检索题，与 ``retrieval_eval_resolved.json`` 中的 expected_chunk_ids 比对，
计算 Hit@1/3/5、MRR、Recall@5（整体 + 按 difficulty），并输出失败案例报告。

设计要点
--------
* chunks 通过生产管线 ``build_golden_chunks()`` 生成（与 resolved 评测集同源、同 chunk_id）。
* 评测集（expected_chunk_ids）是「考试卷」，绝不因检索失败而修改。
* 真实模型 / 真实 Milvus 写入，受环境变量 ``KDBD_EMBEDDING_SMOKE=1`` 门控；
  ``python scripts/benchmark_retrieval.py`` 无该变量时直接退出（不触发下载）。

运行： KDBD_EMBEDDING_SMOKE=1 python scripts/benchmark_retrieval.py
"""

from __future__ import annotations

import os

# Apple Silicon / conda 环境约束：faiss（milvus-lite）与 torch 各自链接一份
# libomp.dylib，同进程先后初始化 OpenMP 会触发 OMP Error #15 直接 abort。
# 在加载任何 faiss / torch 之前设置此 workaround（本项目 arm64 实测稳定）。
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import json
import re
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings  # noqa: E402
from app.embeddings.embedding_engine import (  # noqa: E402
    BgeM3EmbeddingEngine,
    build_embedding_engine,
)
from app.retrieval.retriever import Retriever  # noqa: E402
from app.services.document_indexer import DocumentIndexerService  # noqa: E402
from app.vector_store.milvus_store import MilvusStore  # noqa: E402
from scripts.build_retrieval_eval import (  # noqa: E402
    build_golden_chunks,
    golden_resolved_path,
)

POLICY_ID = "pingan_1810"
TOP_K = 5
REPORT_JSON = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_milvus.json")
REPORT_MD = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_milvus.md")


def _preview(text: str, length: int = 120) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:length]


def _metric_for_query(expected: list[str], retrieved: list[dict]):
    """Compute single-query metrics given expected ids and retrieved hits."""
    top_ids = [r["chunk_id"] for r in retrieved]
    exp_set = set(expected)
    hit1 = 1 if exp_set & set(top_ids[:1]) else 0
    hit3 = 1 if exp_set & set(top_ids[:3]) else 0
    hit5 = 1 if exp_set & set(top_ids[:5]) else 0
    # MRR: rank of first relevant in top5
    mrr = 0.0
    for rank, cid in enumerate(top_ids[:5], start=1):
        if cid in exp_set:
            mrr = 1.0 / rank
            break
    # Recall@5
    found = len(exp_set & set(top_ids[:5]))
    recall5 = (found / len(exp_set)) if exp_set else 0.0
    return {
        "hit1": hit1,
        "hit3": hit3,
        "hit5": hit5,
        "mrr": mrr,
        "recall5": recall5,
        "expected_total": len(exp_set),
        "found_in_top5": found,
    }


def run() -> dict:
    """Run the full benchmark and write JSON + Markdown reports. Returns stats dict."""
    chunks = build_golden_chunks()
    with open(golden_resolved_path(), encoding="utf-8") as f:
        eval_items = json.load(f)

    engine = build_embedding_engine()
    store = MilvusStore()
    indexer = DocumentIndexerService(embedding_engine=engine, milvus_store=store)
    retriever = Retriever(embedding_engine=engine, milvus_store=store)

    # ---- 索引 golden 文档（幂等：先删后插） ----
    t0 = time.perf_counter()
    indexed = indexer.index_policy(POLICY_ID, chunks)
    index_sec = time.perf_counter() - t0
    entity_count = store.count_entities(POLICY_ID)

    # ---- 逐题检索 ----
    per_query = []
    q_embed_total = 0.0
    q_search_total = 0.0
    for item in eval_items:
        q = item["query"]
        t_begin = time.perf_counter()
        results = retriever.retrieve(POLICY_ID, q, top_k=TOP_K)
        # retrieve 内部包含 embed_query + milvus search；粗略拆分不可行，合并计入
        q_search_total += time.perf_counter() - t_begin
        retrieved = [
            {
                "rank": r.rank,
                "chunk_id": r.chunk_id,
                "score": r.score,
                "page_start": r.page_start,
                "page_end": r.page_end,
                "preview": _preview(r.text),
            }
            for r in results
        ]
        expected = item.get("expected_chunk_ids", [])
        m = _metric_for_query(expected, retrieved)
        per_query.append(
            {
                "id": item["id"],
                "query": q,
                "intent": item["intent"],
                "difficulty": item["difficulty"],
                "expected_chunk_ids": expected,
                "retrieved": retrieved,
                **m,
            }
        )

    # ---- 汇总指标 ----
    def _avg(key):
        return round(sum(p[key] for p in per_query) / len(per_query), 4) if per_query else 0.0

    overall = {
        "hit1": _avg("hit1"),
        "hit3": _avg("hit3"),
        "hit5": _avg("hit5"),
        "mrr": _avg("mrr"),
        "recall5": _avg("recall5"),
    }

    by_difficulty: dict[str, dict] = {}
    for p in per_query:
        d = p["difficulty"]
        by_difficulty.setdefault(d, []).append(p)
    difficulty_stats = {}
    for d, items in by_difficulty.items():
        difficulty_stats[d] = {
            "count": len(items),
            "hit1": round(sum(x["hit1"] for x in items) / len(items), 4),
            "hit3": round(sum(x["hit3"] for x in items) / len(items), 4),
            "hit5": round(sum(x["hit5"] for x in items) / len(items), 4),
            "mrr": round(sum(x["mrr"] for x in items) / len(items), 4),
            "recall5": round(sum(x["recall5"] for x in items) / len(items), 4),
        }

    failed1 = [p["id"] for p in per_query if p["hit1"] == 0]
    failed3 = [p["id"] for p in per_query if p["hit3"] == 0]
    failed5 = [p["id"] for p in per_query if p["hit5"] == 0]

    # 数据库大小（Milvus Lite 3.x 以目录形式存储 .db，需递归求和）
    db_path = Path(settings.milvus_uri)

    def _dir_size(p: Path) -> int:
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    db_size = _dir_size(db_path) if db_path.is_dir() else (
        db_path.stat().st_size if db_path.is_file() else 0
    )

    stats = {
        "policy_id": POLICY_ID,
        "embedding_model": settings.embedding_model_name,
        "embedding_dimension": settings.embedding_dimension,
        "metric_type": settings.milvus_metric_type,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "top_k": TOP_K,
        "total_chunks": chunks.chunk_count,
        "indexed_chunks": indexed,
        "entity_count": entity_count,
        "query_count": len(per_query),
        "overall": overall,
        "by_difficulty": difficulty_stats,
        "failed_at_1": failed1,
        "failed_at_3": failed3,
        "failed_at_5": failed5,
        "performance": {
            "index_sec": round(index_sec, 3),
            "avg_ms_per_chunk": round(index_sec / indexed * 1000, 2) if indexed else 0,
            "avg_query_retrieval_ms": round(q_search_total / len(per_query) * 1000, 2)
            if per_query
            else 0,
        },
        "db_file_size_bytes": db_size,
        "score_semantics": "COSINE similarity: higher score = more similar",
        "per_query": per_query,
    }

    REPORT_JSON.write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    REPORT_MD.write_text(_build_markdown(stats), encoding="utf-8")
    return stats


def _build_markdown(stats: dict) -> str:
    o = stats["overall"]
    lines = []
    lines.append("# pingan_1810 Retrieval Benchmark — BGE-M3 + Milvus\n")
    lines.append(
        f"- Model: `{stats['embedding_model']}` (dim={stats['embedding_dimension']})  "
        f"| metric: `{stats['metric_type']}`  | chunk {stats['chunk_size']}/{stats['chunk_overlap']}\n"
    )
    lines.append(
        f"- Indexed chunks: {stats['indexed_chunks']} | entity_count: {stats['entity_count']}  "
        f"| DB size: {stats['db_file_size_bytes']:,} bytes\n"
    )
    lines.append(
        f"- score 语义: **{stats['score_semantics']}**\n"
    )
    lines.append("## Overall\n")
    lines.append(
        f"- Hit@1: **{o['hit1']}**  Hit@3: **{o['hit3']}**  "
        f"Hit@5: **{o['hit5']}**  MRR: **{o['mrr']}**  Recall@5: **{o['recall5']}**\n"
    )
    lines.append("## By difficulty\n")
    lines.append("| difficulty | n | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |")
    lines.append("|---|---|---|---|---|---|---|")
    for d, s in stats["by_difficulty"].items():
        lines.append(
            f"| {d} | {s['count']} | {s['hit1']} | {s['hit3']} | {s['hit5']} | "
            f"{s['mrr']} | {s['recall5']} |"
        )
    lines.append("")
    lines.append("## Failures\n")
    lines.append(f"- FAILED @1: {stats['failed_at_1'] or 'none'}")
    lines.append(f"- FAILED @3: {stats['failed_at_3'] or 'none'}")
    lines.append(f"- FAILED @5: {stats['failed_at_5'] or 'none'}")
    lines.append("")
    lines.append("## Failed queries detail\n")
    shown = False
    for p in stats["per_query"]:
        if p["hit5"] == 0:
            shown = True
            lines.append(f"### {p['id']} [{p['difficulty']}] — {p['query']}\n")
            lines.append(f"- intent: `{p['intent']}`")
            lines.append(f"- expected: {p['expected_chunk_ids']}")
            lines.append(f"- metrics: Hit@1={p['hit1']} Hit@3={p['hit3']} "
                         f"Hit@5={p['hit5']} MRR={p['mrr']} Recall@5={p['recall5']}\n")
            lines.append("Retrieved Top-5:")
            for r in p["retrieved"]:
                lines.append(
                    f"  {r['rank']}. `{r['chunk_id']}` (p{r['page_start']}-{r['page_end']}) "
                    f"score={r['score']:.4f} — {r['preview']}"
                )
            lines.append("")
    if not shown:
        lines.append("_No query failed at Hit@5._\n")
    return "\n".join(lines)


def main() -> None:
    if os.environ.get("KDBD_EMBEDDING_SMOKE") != "1":
        print("SKIP: set KDBD_EMBEDDING_SMOKE=1 to run the real BGE-M3 + Milvus benchmark.")
        sys.exit(2)
    stats = run()
    print(json.dumps({k: v for k, v in stats.items() if k != "per_query"}, ensure_ascii=False, indent=2))
    print(f"\nReport JSON -> {REPORT_JSON}")
    print(f"Report MD   -> {REPORT_MD}")


if __name__ == "__main__":
    main()
