"""Phase 7A Hybrid Retrieval Benchmark（BGE-M3 Dense + Sparse → Milvus → RRF）。

针对 golden document ``pingan_1810``（53 chunks）运行 24 条真实检索题，对比四种设置：

    A) Phase 6 dense baseline（历史值，来自 retrieval_benchmark_bge_m3_milvus.json）
    B) Phase 7 dense-only（来自 hybrid 引擎的 dense 向量，collection=policy_chunks_hybrid）
    C) Phase 7 sparse-only（BGE-M3 lexical_weights，IP 度量）
    D) Phase 7 hybrid-RRF（dense + sparse 两路 AnnSearchRequest + RRFRanker 融合）

计算 Hit@1/3/5、MRR、Recall@5（整体 + 按 difficulty），并输出：
    - 与 Phase 6 baseline 的逐项 Δ（提升/回退）
    - 重点题目 Q05 / Q16 / Q20（尤其 Q20 肾衰竭）在三种模式下的 Top5 召回情况
    - 另附 Q06 / Q15 / Q19 的逐模式 Top5

设计约束（来自 spec）
--------------------
* 不引入 LLM / RAG / Cross-Encoder Reranker / FAISS / LangChain / ES / BM25BuiltInFunction。
* query 只 embed 一次（dense+sparse 同源），三种模式不采用差异化 query preprocessing。
* 评测集（expected_chunk_ids）是「考试卷」，绝不因检索失败而修改。
* 真实模型 / 真实 Milvus 写入，受 ``KDBD_HYBRID_EMBEDDING_SMOKE=1`` 门控；
  另需镜像环境：HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 KMP_DUPLICATE_LIB_OK=TRUE。

运行：
    KDBD_HYBRID_EMBEDDING_SMOKE=1 HF_ENDPOINT=https://hf-mirror.com \\
    HF_HUB_DISABLE_XET=1 python scripts/benchmark_hybrid_retrieval.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List

# Apple Silicon / conda 环境约束：faiss（milvus-lite）与 torch 各自链接一份
# libomp.dylib，同进程先后初始化 OpenMP 会触发 OMP Error #15 直接 abort。
# 必须在加载任何 faiss / torch 之前设置此 workaround（本项目 arm64 实测稳定）。
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings  # noqa: E402
from app.embeddings.hybrid_embedding_engine import (  # noqa: E402
    build_hybrid_embedding_engine,
)
from app.services.document_indexer import (  # noqa: E402
    HybridDocumentIndexerService,
)
from app.vector_store.milvus_store import HybridMilvusStore  # noqa: E402
from scripts.build_retrieval_eval import (  # noqa: E402
    build_golden_chunks,
    golden_resolved_path,
)

POLICY_ID = "pingan_1810"
TOP_K = 5
MODES = ["dense", "sparse", "hybrid"]

# 重点追踪题目（spec 要求）
TRACKED_CRITICAL = ["Q05", "Q16", "Q20"]  # Q20 = 严重慢性肾衰竭条件
TRACKED_EXTRA = ["Q06", "Q15", "Q19"]

# 历史 Phase 6 baseline（若未能读取真实报告则回退到本常量）
PHASE6_FALLBACK = {
    "hit1": 0.5417,
    "hit3": 0.875,
    "hit5": 0.875,
    "mrr": 0.7014,
    "recall5": 0.7708,
}

REPORT_JSON_PHASE6 = golden_resolved_path().with_name(
    "retrieval_benchmark_bge_m3_milvus.json"
)
REPORT_JSON = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_hybrid.json")
REPORT_MD = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_hybrid.md")

# 独立的 hybrid 数据库文件，避免与 Phase 6 的 kandongbaodan.db 混淆统计口径。
HYBRID_DB_URI = str(settings.vector_store_dir / "kandongbaodan_hybrid.db")
HYBRID_COLLECTION = "policy_chunks_hybrid"


def _preview(text: str, length: int = 120) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:length]


def _metric_for_query(expected: list[str], retrieved: list[dict]) -> dict:
    """单题指标：给定 expected ids 与检索命中列表。"""
    top_ids = [r["chunk_id"] for r in retrieved]
    exp_set = set(expected)
    hit1 = 1 if exp_set & set(top_ids[:1]) else 0
    hit3 = 1 if exp_set & set(top_ids[:3]) else 0
    hit5 = 1 if exp_set & set(top_ids[:5]) else 0
    mrr = 0.0
    for rank, cid in enumerate(top_ids[:5], start=1):
        if cid in exp_set:
            mrr = 1.0 / rank
            break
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


def _avg(items: list[dict], key: str) -> float:
    return round(sum(x[key] for x in items) / len(items), 4) if items else 0.0


def _aggregate(per_query: list[dict], mode: str) -> dict:
    """按某一 mode 汇总整体 + 按 difficulty 的指标。"""
    rows = [p["modes"][mode] for p in per_query]
    overall = {
        "hit1": _avg(rows, "hit1"),
        "hit3": _avg(rows, "hit3"),
        "hit5": _avg(rows, "hit5"),
        "mrr": _avg(rows, "mrr"),
        "recall5": _avg(rows, "recall5"),
    }
    by_difficulty: Dict[str, list] = {}
    for r in rows:
        by_difficulty.setdefault(r["difficulty"], []).append(r)
    difficulty_stats = {}
    for d, items in by_difficulty.items():
        difficulty_stats[d] = {
            "count": len(items),
            "hit1": _avg(items, "hit1"),
            "hit3": _avg(items, "hit3"),
            "hit5": _avg(items, "hit5"),
            "mrr": _avg(items, "mrr"),
            "recall5": _avg(items, "recall5"),
        }
    failed1 = [p["id"] for p in per_query if p["modes"][mode]["hit1"] == 0]
    failed3 = [p["id"] for p in per_query if p["modes"][mode]["hit3"] == 0]
    failed5 = [p["id"] for p in per_query if p["modes"][mode]["hit5"] == 0]
    return {
        "overall": overall,
        "by_difficulty": difficulty_stats,
        "failed_at_1": failed1,
        "failed_at_3": failed3,
        "failed_at_5": failed5,
    }


def run() -> dict:
    """执行完整 hybrid benchmark，写入 JSON + Markdown 报告。返回 stats dict。"""
    chunks = build_golden_chunks()
    with open(golden_resolved_path(), encoding="utf-8") as f:
        eval_items = json.load(f)

    engine = build_hybrid_embedding_engine()
    store = HybridMilvusStore(
        uri=HYBRID_DB_URI,
        collection_name=HYBRID_COLLECTION,
        dimension=settings.embedding_dimension,
        metric_type=settings.milvus_metric_type,
    )
    indexer = HybridDocumentIndexerService(embedding_engine=engine, milvus_store=store)

    # ---- 索引 golden 文档（幂等：先删后插，写 dense + sparse 双向量） ----
    t0 = time.perf_counter()
    indexed = indexer.index_policy(POLICY_ID, chunks)
    index_sec = time.perf_counter() - t0
    entity_count = store.count_entities(POLICY_ID)

    # ---- 逐题检索：每种 mode 各跑一遍 ----
    per_query: List[dict] = []
    q_embed_total = 0.0
    mode_search_total = {m: 0.0 for m in MODES}

    for item in eval_items:
        q = item["query"]
        expected = item.get("expected_chunk_ids", [])

        # 单一 embed 入口：dense + sparse 同源，三种模式共享，无差异预处理。
        te = time.perf_counter()
        emb = engine.embed_query(q)
        q_embed_total += time.perf_counter() - te

        modes_result: Dict[str, dict] = {}
        for mode in MODES:
            ts = time.perf_counter()
            if mode == "dense":
                hits = store.dense_search(POLICY_ID, emb.dense.tolist(), top_k=TOP_K)
            elif mode == "sparse":
                hits = store.sparse_search(POLICY_ID, emb.sparse, top_k=TOP_K)
            else:  # hybrid
                hits = store.hybrid_search(
                    POLICY_ID, emb.dense.tolist(), emb.sparse, top_k=TOP_K
                )
            mode_search_total[mode] += time.perf_counter() - ts

            retrieved = [
                {
                    "rank": i + 1,
                    "chunk_id": h["chunk_id"],
                    "score": h.get("score"),
                    "page_start": h.get("page_start"),
                    "page_end": h.get("page_end"),
                    "preview": _preview(h.get("text", "")),
                }
                for i, h in enumerate(hits)
            ]
            m = _metric_for_query(expected, retrieved)
            modes_result[mode] = {
                "difficulty": item["difficulty"],
                "retrieved": retrieved,
                **m,
            }

        per_query.append(
            {
                "id": item["id"],
                "query": q,
                "intent": item["intent"],
                "difficulty": item["difficulty"],
                "expected_chunk_ids": expected,
                "modes": modes_result,
            }
        )

    # ---- 按 mode 汇总 ----
    agg = {m: _aggregate(per_query, m) for m in MODES}

    # ---- Phase 6 历史 baseline（A） ----
    baseline_source = "fallback-constant"
    if REPORT_JSON_PHASE6.is_file():
        try:
            phase6 = json.loads(REPORT_JSON_PHASE6.read_text(encoding="utf-8"))
            baseline_overall = phase6["overall"]
            baseline_source = str(REPORT_JSON_PHASE6)
        except Exception:
            baseline_overall = dict(PHASE6_FALLBACK)
    else:
        baseline_overall = dict(PHASE6_FALLBACK)

    phase6_by_difficulty = {}
    if (
        REPORT_JSON_PHASE6.is_file()
        and baseline_source == str(REPORT_JSON_PHASE6)
    ):
        try:
            phase6 = json.loads(REPORT_JSON_PHASE6.read_text(encoding="utf-8"))
            phase6_by_difficulty = phase6.get("by_difficulty", {})
        except Exception:
            phase6_by_difficulty = {}

    # ---- 计算 Δ（hybrid - phase6） ----
    def _delta(cur: float, base: float) -> float:
        return round(cur - base, 4)

    delta = {
        k: _delta(agg["hybrid"]["overall"][k], baseline_overall.get(k, 0.0))
        for k in ("hit1", "hit3", "hit5", "mrr", "recall5")
    }

    # ---- 重点题目逐模式 Top5 ----
    def _track(ids: List[str]) -> dict:
        out = {}
        for p in per_query:
            if p["id"] in ids:
                out[p["id"]] = {
                    "query": p["query"],
                    "intent": p["intent"],
                    "difficulty": p["difficulty"],
                    "expected_chunk_ids": p["expected_chunk_ids"],
                    "modes": {
                        m: {
                            "hit5": p["modes"][m]["hit5"],
                            "found_in_top5": p["modes"][m]["found_in_top5"],
                            "expected_total": p["modes"][m]["expected_total"],
                            "top5": [
                                {
                                    "rank": r["rank"],
                                    "chunk_id": r["chunk_id"],
                                    "score": r["score"],
                                    "page_start": r["page_start"],
                                    "page_end": r["page_end"],
                                    "preview": r["preview"],
                                }
                                for r in p["modes"][m]["retrieved"]
                            ],
                        }
                        for m in MODES
                    },
                }
        return out

    tracked = {
        "critical": _track(TRACKED_CRITICAL),
        "extra": _track(TRACKED_EXTRA),
    }

    # ---- 数据库大小（Milvus Lite 3.x 以目录形式存储 .db，需递归求和） ----
    db_path = Path(HYBRID_DB_URI)

    def _dir_size(p: Path) -> int:
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

    db_size = _dir_size(db_path) if db_path.is_dir() else (
        db_path.stat().st_size if db_path.is_file() else 0
    )

    n_q = len(per_query)
    stats = {
        "policy_id": POLICY_ID,
        "phase": "7A",
        "embedding_model": settings.embedding_model_name,
        "embedding_dimension": settings.embedding_dimension,
        "dense_metric_type": settings.milvus_metric_type,
        "sparse_metric_type": "IP",
        "fusion": "RRFRanker(k=60)",
        "collection": HYBRID_COLLECTION,
        "db_uri": HYBRID_DB_URI,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "top_k": TOP_K,
        "total_chunks": chunks.chunk_count,
        "indexed_chunks": indexed,
        "entity_count": entity_count,
        "query_count": n_q,
        "baseline_source": baseline_source,
        "phase6_baseline": baseline_overall,
        "phase6_by_difficulty": phase6_by_difficulty,
        "phase7": {
            m: {
                "overall": agg[m]["overall"],
                "by_difficulty": agg[m]["by_difficulty"],
                "failed_at_1": agg[m]["failed_at_1"],
                "failed_at_3": agg[m]["failed_at_3"],
                "failed_at_5": agg[m]["failed_at_5"],
            }
            for m in MODES
        },
        "delta_hybrid_vs_phase6": delta,
        "tracked_queries": tracked,
        "performance": {
            "embed_and_index_sec": round(index_sec, 3),
            "avg_ms_per_chunk_index": round(index_sec / indexed * 1000, 2) if indexed else 0,
            "avg_query_embed_ms": round(q_embed_total / n_q * 1000, 2) if n_q else 0,
            "avg_query_dense_search_ms": round(mode_search_total["dense"] / n_q * 1000, 2)
            if n_q else 0,
            "avg_query_sparse_search_ms": round(mode_search_total["sparse"] / n_q * 1000, 2)
            if n_q else 0,
            "avg_query_hybrid_search_ms": round(mode_search_total["hybrid"] / n_q * 1000, 2)
            if n_q else 0,
        },
        "db_file_size_bytes": db_size,
        "score_semantics": (
            "dense=COSINE(higher=better); sparse=IP(higher=better); "
            "hybrid=RRF score(higher rank=better)"
        ),
        "notes": [
            "Phase 7A 不引入 LLM/RAG/Cross-Encoder Reranker/FAISS/BM25BuiltInFunction。",
            "query 仅 embed 一次（dense+sparse 同源），三种模式无差异 preprocessing。",
            "评测集 expected_chunk_ids 为考试卷，未因检索结果而修改。",
            "Phase 6 baseline（A）来自历史报告或回退常量，未在本脚本重新运行。",
        ],
        "per_query": per_query,
    }

    REPORT_JSON.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT_MD.write_text(_build_markdown(stats), encoding="utf-8")
    return stats


def _fmt(v) -> str:
    return f"{v:.4f}" if isinstance(v, float) else str(v)


def _build_markdown(stats: dict) -> str:
    L = []
    L.append("# pingan_1810 Hybrid Retrieval Benchmark — BGE-M3 Dense+Sparse → Milvus → RRF\n")
    L.append(
        f"- Model: `{stats['embedding_model']}` (dim={stats['embedding_dimension']})  "
        f"| dense metric: `{stats['dense_metric_type']}` | sparse metric: `{stats['sparse_metric_type']}`  "
        f"| fusion: `{stats['fusion']}`\n"
    )
    L.append(
        f"- Collection: `{stats['collection']}` | chunk {stats['chunk_size']}/{stats['chunk_overlap']}  "
        f"| Indexed: {stats['indexed_chunks']} | entity_count: {stats['entity_count']}  "
        f"| DB size: {stats['db_file_size_bytes']:,} bytes\n"
    )
    L.append(f"- Baseline (A, Phase 6 dense) source: `{stats['baseline_source']}`\n")
    L.append(f"- score 语义: **{stats['score_semantics']}**\n")

    # ---- 总体对比表 ----
    L.append("## Overall 对比（A/B/C/D）\n")
    L.append("| 设置 | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |")
    L.append("|---|---|---|---|---|---|")
    p6 = stats["phase6_baseline"]
    L.append(
        f"| A) Phase6 dense baseline | {_fmt(p6['hit1'])} | {_fmt(p6['hit3'])} | "
        f"{_fmt(p6['hit5'])} | {_fmt(p6['mrr'])} | {_fmt(p6['recall5'])} |"
    )
    for m, label in [("dense", "B) P7 dense-only"), ("sparse", "C) P7 sparse-only"),
                     ("hybrid", "D) P7 hybrid-RRF")]:
        o = stats["phase7"][m]["overall"]
        L.append(
            f"| {label} | {_fmt(o['hit1'])} | {_fmt(o['hit3'])} | {_fmt(o['hit5'])} | "
            f"{_fmt(o['mrr'])} | {_fmt(o['recall5'])} |"
        )
    d = stats["delta_hybrid_vs_phase6"]
    L.append(
        f"| **Δ hybrid − Phase6** | **{_fmt(d['hit1'])}** | **{_fmt(d['hit3'])}** | "
        f"**{_fmt(d['hit5'])}** | **{_fmt(d['mrr'])}** | **{_fmt(d['recall5'])}** |"
    )
    L.append("")

    # ---- 按 difficulty ----
    L.append("## By difficulty（hybrid vs Phase6 baseline）\n")
    diffs = sorted(set(stats["phase7"]["hybrid"]["by_difficulty"].keys()) |
                   set(stats.get("phase6_by_difficulty", {}).keys()))
    L.append("| difficulty | n | 设置 | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for diff in diffs:
        ph6 = stats.get("phase6_by_difficulty", {}).get(diff)
        if ph6:
            L.append(
                f"| {diff} | {ph6.get('count','-')} | A) Phase6 | "
                f"{_fmt(ph6['hit1'])} | {_fmt(ph6['hit3'])} | {_fmt(ph6['hit5'])} | "
                f"{_fmt(ph6['mrr'])} | {_fmt(ph6['recall5'])} |"
            )
        hy = stats["phase7"]["hybrid"]["by_difficulty"].get(diff)
        if hy:
            L.append(
                f"| {diff} | {hy['count']} | D) hybrid | "
                f"{_fmt(hy['hit1'])} | {_fmt(hy['hit3'])} | {_fmt(hy['hit5'])} | "
                f"{_fmt(hy['mrr'])} | {_fmt(hy['recall5'])} |"
            )
    L.append("")

    # ---- 各 mode 失败集合 ----
    L.append("## Failures per mode\n")
    for m in MODES:
        f = stats["phase7"][m]
        L.append(
            f"- **{m}**: FAILED@1={f['failed_at_1'] or 'none'}  "
            f"FAILED@3={f['failed_at_3'] or 'none'}  FAILED@5={f['failed_at_5'] or 'none'}"
        )
    p6f = stats.get("phase6_by_difficulty")  # not used directly; baseline failures unavailable
    L.append("")

    # ---- 重点题目 ----
    L.append("## 重点题目逐模式 Top5\n")
    for grp, key in [("critical (Q05/Q16/Q20)", "critical"), ("extra (Q06/Q15/Q19)", "extra")]:
        L.append(f"### {grp}\n")
        for qid, info in stats["tracked_queries"][key].items():
            L.append(f"#### {qid} [{info['difficulty']}] — {info['query']}\n")
            L.append(f"- intent: `{info['intent']}`")
            L.append(f"- expected: {info['expected_chunk_ids']}\n")
            for m in MODES:
                md = info["modes"][m]
                L.append(
                    f"**{m}**: Hit@5={md['hit5']} "
                    f"(found {md['found_in_top5']}/{md['expected_total']})"
                )
                for r in md["top5"]:
                    sc = r["score"]
                    sc_s = f"{sc:.4f}" if isinstance(sc, (int, float)) else str(sc)
                    L.append(
                        f"    {r['rank']}. `{r['chunk_id']}` (p{r['page_start']}-{r['page_end']}) "
                        f"score={sc_s} — {r['preview']}"
                    )
                L.append("")
    L.append("")

    # ---- 性能 ----
    L.append("## Performance\n")
    perf = stats["performance"]
    for k, v in perf.items():
        L.append(f"- {k}: {v}")
    L.append("")

    # ---- Notes ----
    L.append("## Notes\n")
    for n in stats["notes"]:
        L.append(f"- {n}")
    L.append("")

    return "\n".join(L)


def main() -> None:
    if os.environ.get("KDBD_HYBRID_EMBEDDING_SMOKE") != "1":
        print(
            "SKIP: set KDBD_HYBRID_EMBEDDING_SMOKE=1 (plus HF_ENDPOINT/HF_HUB_DISABLE_XET/"
            "KMP_DUPLICATE_LIB_OK) to run the real BGE-M3 hybrid benchmark."
        )
        sys.exit(2)
    stats = run()
    print(
        json.dumps(
            {k: v for k, v in stats.items() if k not in ("per_query", "tracked_queries")},
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"\nReport JSON -> {REPORT_JSON}")
    print(f"Report MD   -> {REPORT_MD}")


if __name__ == "__main__":
    main()
