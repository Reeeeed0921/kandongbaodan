"""Phase 7B Reranker Benchmark（BGE-M3 Hybrid → Candidate Top10 → Cross-Encoder Reranker → Top5）。

针对 golden document ``pingan_1810``（53 chunks）运行 24 条真实检索题，对比三种设置：

    A) Phase 6 Dense baseline（历史报告 retrieval_benchmark_bge_m3_milvus.json）
    B) Phase 7A Hybrid-RRF（历史报告 retrieval_benchmark_bge_m3_hybrid.json）
    C) Phase 7B Hybrid Top10 + Local BGE Reranker（BAAI/bge-reranker-v2-m3）→ Top5

额外计算「候选上限」指标（代表 Reranker 可达召回上限）：
    Candidate: Hybrid Hit@10 / Recall@10
    Final    : Hit@1 / Hit@3 / Hit@5 / MRR / Recall@5

设计约束（来自 spec）
--------------------
* 不引入 LLM / RAG / FAISS / LangChain / ES / BM25BuiltInFunction。
* Reranker 经统一 Reranker 抽象接入（provider 可插拔）；本阶段只实现 local_bge，
  cloud 仅留接口（见 app/reranking/cloud.py），不调用任何真实外部 API。
* 评测集（expected_chunk_ids）是「考试卷」，绝不因检索/重排失败而修改。
* candidate_k=10 / final_k=5 固定，不在 24 题上做 per-query 调参。
* 真实 reranker 受 ``KDBD_RERANKER_SMOKE=1`` 门控；
  另需镜像环境：HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 KMP_DUPLICATE_LIB_OK=TRUE。

运行：
    KDBD_RERANKER_SMOKE=1 HF_ENDPOINT=https://hf-mirror.com \\
    HF_HUB_DISABLE_XET=1 python scripts/benchmark_reranker.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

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
from app.reranking.local_bge import LocalBGEReranker  # noqa: E402
from app.schemas.retrieval import RetrievalResult  # noqa: E402
from scripts.build_retrieval_eval import (  # noqa: E402
    build_golden_chunks,
    golden_resolved_path,
)

POLICY_ID = "pingan_1810"
TOP_K = 5                       # final_k（reranker 输出）
CANDIDATE_K = settings.reranker_candidate_k  # 默认 10

# 重点追踪题目（spec item 17）
TRACKED = ["Q02", "Q05", "Q06", "Q15", "Q16", "Q19", "Q20"]

# 历史报告路径
REPORT_JSON_PHASE6 = golden_resolved_path().with_name(
    "retrieval_benchmark_bge_m3_milvus.json"
)
REPORT_JSON_PHASE7A = golden_resolved_path().with_name(
    "retrieval_benchmark_bge_m3_hybrid.json"
)
REPORT_JSON = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_reranker.json")
REPORT_MD = golden_resolved_path().with_name("retrieval_benchmark_bge_m3_reranker.md")

# 复用 Phase 7A 的 hybrid 数据库（已索引 53 chunks）
HYBRID_DB_URI = str(settings.vector_store_dir / "kandongbaodan_hybrid.db")
HYBRID_COLLECTION = "policy_chunks_hybrid"

MODE_LABELS = {
    "dense": "A) Phase 6 Dense",
    "hybrid": "B) Phase 7A Hybrid-RRF",
    "hybrid_rerank": "C) Phase 7B Hybrid+Reranker",
}


def _preview(text: str, length: int = 120) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:length]


def _metric_for_query(expected: list[str], retrieved_ids: list[str]) -> dict:
    """单题指标：给定 expected ids 与检索/重排命中的 chunk_id 列表。"""
    exp_set = set(expected)
    hit1 = 1 if exp_set & set(retrieved_ids[:1]) else 0
    hit3 = 1 if exp_set & set(retrieved_ids[:3]) else 0
    hit5 = 1 if exp_set & set(retrieved_ids[:5]) else 0
    mrr = 0.0
    for rank, cid in enumerate(retrieved_ids[:5], start=1):
        if cid in exp_set:
            mrr = 1.0 / rank
            break
    found = len(exp_set & set(retrieved_ids[:5]))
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


def _load_historical(retrieved_selector, metrics_selector):
    """从历史事件报告读 per_query（retrieved + 指标），供 A/B 两条设置复用。

    retrieved_selector(item) -> list[dict]（每个含 chunk_id 等）
    metrics_selector(item)    -> dict（hit1/hit3/hit5/mrr/recall5）
    """
    with open(golden_resolved_path(), encoding="utf-8") as f:
        eval_items = json.load(f)
    # 建立 id -> eval_item 映射
    eval_by_id = {it["id"]: it for it in eval_items}
    return eval_by_id


def run() -> dict:
    """执行完整 reranker benchmark，写入 JSON + Markdown 报告。返回 stats dict。"""
    chunks = build_golden_chunks()

    # ---------- 构建 hybrid 检索 + reranker ----------
    engine = build_hybrid_embedding_engine()
    store = HybridMilvusStore(
        uri=HYBRID_DB_URI,
        collection_name=HYBRID_COLLECTION,
        dimension=settings.embedding_dimension,
        metric_type=settings.milvus_metric_type,
    )
    indexer = HybridDocumentIndexerService(embedding_engine=engine, milvus_store=store)

    # 幂等索引：若实体数已等于 chunk 数则跳过（Phase 7A 已写入），否则删后重插。
    entity_count = store.count_entities(POLICY_ID)
    if entity_count != chunks.chunk_count:
        t0 = time.perf_counter()
        indexer.index_policy(POLICY_ID, chunks)
        index_sec = time.perf_counter() - t0
        entity_count = store.count_entities(POLICY_ID)
    else:
        index_sec = 0.0

    reranker = LocalBGEReranker()  # lazy load，首次 rerank 才加载权重

    with open(golden_resolved_path(), encoding="utf-8") as f:
        eval_items = json.load(f)

    # ---------- 逐题：candidate Top10 → rerank → Final Top5 ----------
    per_query: List[dict] = []
    tracked_detail: Dict[str, dict] = {}
    q_embed_total = 0.0
    cand_search_total = 0.0
    rerank_total = 0.0

    for item in eval_items:
        q = item["query"]
        expected = item.get("expected_chunk_ids", [])

        te = time.perf_counter()
        emb = engine.embed_query(q)
        q_embed_total += time.perf_counter() - te

        # ---- Candidate：Hybrid Top10 ----
        ts = time.perf_counter()
        cand_hits = store.hybrid_search(POLICY_ID, emb.dense.tolist(), emb.sparse, top_k=CANDIDATE_K)
        cand_search_total += time.perf_counter() - ts

        candidates: List[RetrievalResult] = []
        for i, h in enumerate(cand_hits, start=1):
            candidates.append(
                RetrievalResult(
                    chunk_id=h["chunk_id"],
                    policy_id=h.get("policy_id") or POLICY_ID,
                    text=h.get("text", ""),
                    page_start=h.get("page_start", 0),
                    page_end=h.get("page_end", 0),
                    score=h.get("score", 0.0),
                    rank=i,
                    source_file=h.get("source_file", ""),
                )
            )
        cand_ids = [c.chunk_id for c in candidates]
        cand_metric = _metric_for_query(expected, cand_ids)  # 以 Top10 计算候选上限
        cand_metric10 = {
            "hit10": 1 if (set(expected) & set(cand_ids[:10])) else 0,
            "recall10": (
                len(set(expected) & set(cand_ids[:10])) / len(set(expected))
                if expected
                else 0.0
            ),
        }

        # ---- Final：Reranker → Top5 ----
        tr = time.perf_counter()
        reranked = reranker.rerank(q, candidates, top_k=TOP_K)
        rerank_total += time.perf_counter() - tr

        reranked_ids = [r.chunk_id for r in reranked]
        final_metric = _metric_for_query(expected, reranked_ids)

        # 构造 P7B 的 retrieved（含 reranker 信号，供报告展示）
        p7b_retrieved = [
            {
                "rank": i + 1,
                "chunk_id": r.chunk_id,
                "score": r.retrieval_score,
                "retrieval_rank": r.retrieval_rank,
                "reranker_score": r.reranker_score,
                "rerank_rank": r.rerank_rank,
                "page_start": r.page_start,
                "page_end": r.page_end,
                "preview": _preview(r.text),
            }
            for i, r in enumerate(reranked)
        ]

        # candidate 展示（Top10，含 retrieval_rank/score + 重排后 reranker_score/rerank_rank）
        cand_rows = []
        rerank_by_cid = {r.chunk_id: r for r in reranked}
        for c in candidates:
            rr = rerank_by_cid.get(c.chunk_id)
            cand_rows.append(
                {
                    "chunk_id": c.chunk_id,
                    "retrieval_rank": c.rank,
                    "retrieval_score": c.score,
                    "reranker_score": (rr.reranker_score if rr else None),
                    "rerank_rank": (rr.rerank_rank if rr else None),
                    "in_final": rr is not None,
                    "preview": _preview(c.text),
                }
            )

        per_query.append(
            {
                "id": item["id"],
                "query": q,
                "intent": item["intent"],
                "difficulty": item["difficulty"],
                "expected_chunk_ids": expected,
                "modes": {
                    "hybrid_rerank": {
                        "difficulty": item["difficulty"],
                        "retrieved": p7b_retrieved,
                        **final_metric,
                    }
                },
                "candidate": {
                    "ids": cand_ids,
                    "hit10": cand_metric10["hit10"],
                    "recall10": round(cand_metric10["recall10"], 4),
                    "rows": cand_rows,
                },
            }
        )

        if item["id"] in TRACKED:
            tracked_detail[item["id"]] = {
                "query": q,
                "intent": item["intent"],
                "difficulty": item["difficulty"],
                "expected_chunk_ids": expected,
                "final_hit5": final_metric["hit5"],
                "final_found": final_metric["found_in_top5"],
                "expected_total": final_metric["expected_total"],
                "candidate_hit10": cand_metric10["hit10"],
                "candidate_recall10": round(cand_metric10["recall10"], 4),
                "candidate_top10": cand_rows,
                "final_top5": p7b_retrieved,
            }

    # ---------- 读取历史 A/B 两条设置 ----------
    p6 = json.loads(REPORT_JSON_PHASE6.read_text(encoding="utf-8")) if REPORT_JSON_PHASE6.is_file() else None
    p7a = json.loads(REPORT_JSON_PHASE7A.read_text(encoding="utf-8")) if REPORT_JSON_PHASE7A.is_file() else None

    eval_by_id = {it["id"]: it for it in eval_items}

    # 把 A/B 的 retrieved 也塞进 per_query，便于统一聚合 + 展示
    for p in per_query:
        qid = p["id"]
        # A) Phase 6 Dense
        if p6:
            p6_item = next((x for x in p6["per_query"] if x["id"] == qid), None)
            if p6_item:
                ids = [r["chunk_id"] for r in p6_item["retrieved"]]
                m = _metric_for_query(p["expected_chunk_ids"], ids)
                p["modes"]["dense"] = {
                    "difficulty": p["difficulty"],
                    "retrieved": p6_item["retrieved"],
                    **m,
                }
        # B) Phase 7A Hybrid-RRF
        if p7a:
            p7a_item = next((x for x in p7a["per_query"] if x["id"] == qid), None)
            if p7a_item:
                ids = [r["chunk_id"] for r in p7a_item["modes"]["hybrid"]["retrieved"]]
                m = _metric_for_query(p["expected_chunk_ids"], ids)
                p["modes"]["hybrid"] = {
                    "difficulty": p["difficulty"],
                    "retrieved": p7a_item["modes"]["hybrid"]["retrieved"],
                    **m,
                }

    # ---------- 聚合 ----------
    agg = {m: _aggregate(per_query, m) for m in ("dense", "hybrid", "hybrid_rerank")}

    p6_overall = (
        p6["overall"]
        if p6
        else {"hit1": 0.5417, "hit3": 0.875, "hit5": 0.875, "mrr": 0.7014, "recall5": 0.7708}
    )
    p7a_overall = (
        p7a["phase7"]["hybrid"]["overall"]
        if p7a
        else agg["hybrid"]["overall"]
    )
    p7a_by_diff = (
        p7a.get("phase7", {}).get("hybrid", {}).get("by_difficulty", {})
        if p7a
        else agg["hybrid"]["by_difficulty"]
    )
    p6_by_diff = (p6.get("by_difficulty", {}) if p6 else {})

    # 候选上限（C 的 hybrid Top10）整体
    candidate_overall = {
        "hit10": _avg([p["candidate"] for p in per_query], "hit10"),
        "recall10": _avg([p["candidate"] for p in per_query], "recall10"),
    }
    cand_by_diff: Dict[str, list] = {}
    for p in per_query:
        cand_by_diff.setdefault(p["difficulty"], []).append(p["candidate"])
    candidate_by_difficulty = {
        d: {
            "count": len(items),
            "hit10": _avg(items, "hit10"),
            "recall10": _avg(items, "recall10"),
        }
        for d, items in cand_by_diff.items()
    }

    # ---------- Δ（C - A, C - B） ----------
    def _delta(cur, base):
        return round(cur - base, 4)

    delta_vs_p6 = {k: _delta(agg["hybrid_rerank"]["overall"][k], p6_overall.get(k, 0.0))
                   for k in ("hit1", "hit3", "hit5", "mrr", "recall5")}
    delta_vs_p7a = {k: _delta(agg["hybrid_rerank"]["overall"][k], p7a_overall.get(k, 0.0))
                    for k in ("hit1", "hit3", "hit5", "mrr", "recall5")}

    # ---------- 数据库大小 ----------
    db_path = Path(HYBRID_DB_URI)

    def _dir_size(pth: Path) -> int:
        return sum(f.stat().st_size for f in pth.rglob("*") if f.is_file())

    db_size = _dir_size(db_path) if db_path.is_dir() else (
        db_path.stat().st_size if db_path.is_file() else 0
    )

    n_q = len(per_query)
    # 模型加载耗时（首次 rerank 时记录）
    reranker_load_sec = reranker.load_sec

    perf = {
        "reranker_model": reranker._model_name,
        "reranker_load_sec": round(reranker_load_sec, 3) if reranker_load_sec else None,
        "device": settings.reranker_device,
        "use_fp16": settings.reranker_use_fp16,
        "embed_and_index_sec": round(index_sec, 3),
        "avg_query_embed_ms": round(q_embed_total / n_q * 1000, 2) if n_q else 0,
        "avg_hybrid_candidate_search_ms": round(cand_search_total / n_q * 1000, 2) if n_q else 0,
        "avg_reranker_inference_ms": round(rerank_total / n_q * 1000, 2) if n_q else 0,
        "end_to_end_total_sec": round(
            q_embed_total + cand_search_total + rerank_total + index_sec, 3
        ),
        "candidate_k": CANDIDATE_K,
        "final_k": TOP_K,
        "cpu_ram_note": "Apple Silicon (arm64)；reranker 在 CPU 单进程运行，未做并发/批处理优化",
    }

    stats = {
        "policy_id": POLICY_ID,
        "phase": "7B",
        "reranker_provider": "local_bge",
        "reranker_model": reranker._model_name,
        "reranker_device": settings.reranker_device,
        "reranker_use_fp16": settings.reranker_use_fp16,
        "embedding_model": settings.embedding_model_name,
        "candidate_k": CANDIDATE_K,
        "final_k": TOP_K,
        "collection": HYBRID_COLLECTION,
        "db_uri": HYBRID_DB_URI,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "total_chunks": chunks.chunk_count,
        "indexed_chunks": entity_count,
        "entity_count": entity_count,
        "query_count": n_q,
        "phase6_baseline": p6_overall,
        "phase7a_baseline": p7a_overall,
        "phase6_by_difficulty": p6_by_diff,
        "phase7a_by_difficulty": p7a_by_diff,
        "comparison": {
            "dense": agg["dense"]["overall"],
            "hybrid": agg["hybrid"]["overall"],
            "hybrid_rerank": agg["hybrid_rerank"]["overall"],
        },
        "candidate_overall": candidate_overall,
        "candidate_by_difficulty": candidate_by_difficulty,
        "delta_reranker_vs_phase6": delta_vs_p6,
        "delta_reranker_vs_phase7a": delta_vs_p7a,
        "by_difficulty": {
            m: agg[m]["by_difficulty"] for m in ("dense", "hybrid", "hybrid_rerank")
        },
        "failures": {
            m: {
                "failed_at_1": agg[m]["failed_at_1"],
                "failed_at_3": agg[m]["failed_at_3"],
                "failed_at_5": agg[m]["failed_at_5"],
            }
            for m in ("dense", "hybrid", "hybrid_rerank")
        },
        "tracked_queries": tracked_detail,
        "performance": perf,
        "db_file_size_bytes": db_size,
        "score_semantics": (
            "hybrid retrieval score = RRF(higher rank=better); "
            "reranker_score = BGE reranker relevance(higher=more relevant)"
        ),
        "notes": [
            "Phase 7B 不引入 LLM/RAG/FAISS/BM25；Reranker 经统一抽象接入，provider 可插拔。",
            "local_bge 使用 FlagEmbedding FlagReranker(BAAI/bge-reranker-v2-m3)，device=cpu, use_fp16=False。",
            "cloud provider 仅预留接口（app/reranking/cloud.py），不调用任何真实外部 API。",
            "candidate_k=10 / final_k=5 固定，未在 24 题上做 per-query 调参。",
            "评测集 expected_chunk_ids 为考试卷，未因检索/重排结果而修改。",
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
    L.append("# pingan_1810 Reranker Benchmark — Hybrid Top10 + BGE Cross-Encoder → Top5\n")
    L.append(
        f"- Embedding: `{stats['embedding_model']}` | Candidate: Hybrid Top{stats['candidate_k']} "
        f"(RRF) | Final: Top{stats['final_k']}\n"
    )
    L.append(
        f"- Reranker: provider=`{stats['reranker_provider']}` model=`{stats['reranker_model']}` "
        f"device=`{stats['reranker_device']}` use_fp16={stats['reranker_use_fp16']}\n"
    )
    L.append(
        f"- Collection: `{stats['collection']}` | Indexed: {stats['indexed_chunks']}  "
        f"| entity_count: {stats['entity_count']}  | DB size: {stats['db_file_size_bytes']:,} bytes\n"
    )
    L.append(f"- score 语义: **{stats['score_semantics']}**\n")

    # ---- 总体对比表 ----
    L.append("## Overall 对比（A / B / C + 候选上限）\n")
    L.append("| 设置 | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |")
    L.append("|---|---|---|---|---|---|")
    p6 = stats["phase6_baseline"]
    L.append(
        f"| A) Phase6 Dense | {_fmt(p6['hit1'])} | {_fmt(p6['hit3'])} | {_fmt(p6['hit5'])} | "
        f"{_fmt(p6['mrr'])} | {_fmt(p6['recall5'])} |"
    )
    pa = stats["phase7a_baseline"]
    L.append(
        f"| B) Phase7A Hybrid-RRF | {_fmt(pa['hit1'])} | {_fmt(pa['hit3'])} | {_fmt(pa['hit5'])} | "
        f"{_fmt(pa['mrr'])} | {_fmt(pa['recall5'])} |"
    )
    c = stats["comparison"]["hybrid_rerank"]
    L.append(
        f"| C) Phase7B Hybrid+Reranker | {_fmt(c['hit1'])} | {_fmt(c['hit3'])} | {_fmt(c['hit5'])} | "
        f"{_fmt(c['mrr'])} | {_fmt(c['recall5'])} |"
    )
    co = stats["candidate_overall"]
    L.append(
        f"| → Candidate (Hybrid Top{stats['candidate_k']}) | - | - | Hit@10={_fmt(co['hit10'])} | - | "
        f"Recall@10={_fmt(co['recall10'])} |"
    )
    d6 = stats["delta_reranker_vs_phase6"]
    L.append(
        f"| **Δ (C − A) Phase6** | **{_fmt(d6['hit1'])}** | **{_fmt(d6['hit3'])}** | **{_fmt(d6['hit5'])}** | "
        f"**{_fmt(d6['mrr'])}** | **{_fmt(d6['recall5'])}** |"
    )
    da = stats["delta_reranker_vs_phase7a"]
    L.append(
        f"| **Δ (C − B) Phase7A** | **{_fmt(da['hit1'])}** | **{_fmt(da['hit3'])}** | **{_fmt(da['hit5'])}** | "
        f"**{_fmt(da['mrr'])}** | **{_fmt(da['recall5'])}** |"
    )
    L.append("")

    # ---- 按 difficulty ----
    L.append("## By difficulty\n")
    diffs = sorted(set(stats["by_difficulty"]["hybrid_rerank"].keys()) |
                   set(stats.get("phase6_by_difficulty", {}).keys()) |
                   set(stats.get("phase7a_by_difficulty", {}).keys()))
    L.append("| difficulty | n | 设置 | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for diff in diffs:
        ph6 = stats.get("phase6_by_difficulty", {}).get(diff)
        if ph6:
            L.append(
                f"| {diff} | {ph6.get('count','-')} | A) Phase6 | {_fmt(ph6['hit1'])} | {_fmt(ph6['hit3'])} | "
                f"{_fmt(ph6['hit5'])} | {_fmt(ph6['mrr'])} | {_fmt(ph6['recall5'])} |"
            )
        ph7a = stats.get("phase7a_by_difficulty", {}).get(diff)
        if ph7a:
            L.append(
                f"| {diff} | {ph7a.get('count','-')} | B) Phase7A | {_fmt(ph7a['hit1'])} | {_fmt(ph7a['hit3'])} | "
                f"{_fmt(ph7a['hit5'])} | {_fmt(ph7a['mrr'])} | {_fmt(ph7a['recall5'])} |"
            )
        cb = stats["by_difficulty"]["hybrid_rerank"].get(diff)
        if cb:
            L.append(
                f"| {diff} | {cb['count']} | C) Phase7B | {_fmt(cb['hit1'])} | {_fmt(cb['hit3'])} | "
                f"{_fmt(cb['hit5'])} | {_fmt(cb['mrr'])} | {_fmt(cb['recall5'])} |"
            )
        # candidate recall@10 by diff
        cc = stats["candidate_by_difficulty"].get(diff)
        if cc:
            L.append(
                f"| {diff} | {cc['count']} | → Candidate | - | - | Hit@10={_fmt(cc['hit10'])} | - | "
                f"Recall@10={_fmt(cc['recall10'])} |"
            )
    L.append("")

    # ---- 失败集合 ----
    L.append("## Failures\n")
    for m, label in [("dense", "A) Phase6 Dense"), ("hybrid", "B) Phase7A Hybrid"),
                     ("hybrid_rerank", "C) Phase7B Reranker")]:
        f = stats["failures"][m]
        L.append(
            f"- **{label}**: FAILED@1={f['failed_at_1'] or 'none'}  "
            f"FAILED@3={f['failed_at_3'] or 'none'}  FAILED@5={f['failed_at_5'] or 'none'}"
        )
    L.append("")

    # ---- 重点题目（含候选 Top10 → 重排 Top5） ----
    L.append("## 重点题目：Hybrid Candidate Top10 → Reranker Final Top5\n")
    for qid in TRACKED:
        info = stats["tracked_queries"].get(qid)
        if not info:
            continue
        L.append(f"### {qid} [{info['difficulty']}] — {info['query']}\n")
        L.append(f"- intent: `{info['intent']}`")
        L.append(f"- expected: {info['expected_chunk_ids']}")
        L.append(
            f"- **Final Hit@5={info['final_hit5']}** (found {info['final_found']}/{info['expected_total']}) | "
            f"**Candidate Hit@10={info['candidate_hit10']}**, Recall@10={_fmt(info['candidate_recall10'])}"
        )
        L.append("")
        L.append("**Candidate Top10（Hybrid）→ Rerank：**")
        L.append("| retr_rank | retr_score | chunk_id | reranker_score | rerank_rank | in_final | preview |")
        L.append("|---|---|---|---|---|---|---|")
        for r in info["candidate_top10"]:
            rs = f"{r['reranker_score']:.4f}" if r["reranker_score"] is not None else "-"
            rrk = str(r["rerank_rank"]) if r["rerank_rank"] is not None else "-"
            L.append(
                f"| {r['retrieval_rank']} | {r['retrieval_score']:.4f} | `{r['chunk_id']}` | {rs} | "
                f"{rrk} | {'✓' if r['in_final'] else ''} | {r['preview'][:60]} |"
            )
        L.append("")
        L.append("**Final Top5（Reranker 输出）：**")
        for r in info["final_top5"]:
            sc = f"{r['reranker_score']:.4f}" if isinstance(r['reranker_score'], (int, float)) else str(r['reranker_score'])
            L.append(
                f"    {r['rerank_rank']}. `{r['chunk_id']}` "
                f"(retr_rank={r['retrieval_rank']}, reranker_score={sc}) — {r['preview'][:70]}"
            )
        L.append("")

    # ---- 失败归类（spec item 23） ----
    L.append("## Failure Taxonomy（剩余失败，仅记录不自动修复）\n")
    reranker_fail = stats["failures"]["hybrid_rerank"]
    for at_k, label in [(1, "@1"), (3, "@3"), (5, "@5")]:
        fids = reranker_fail[f"failed_at_{at_k}"]
        for qid in fids:
            info = stats["tracked_queries"].get(qid)
            cand_hit = info["candidate_hit10"] if info else None
            if cand_hit == 0:
                cls = "candidate_recall_failure（正确 evidence 未进入 Hybrid Top10）"
            elif at_k >= 5 and info and info["final_found"] == 0:
                cls = "reranking_failure（进入候选但 reranker 未把正确项提到 Top5）"
            elif at_k == 1:
                cls = "top_rank_failure（命中 Top5 但 reranker 未排到第 1）"
            else:
                cls = "multi_evidence_partial / chunking_issue（需人工核查）"
            L.append(f"- {qid} failed{label}: {cls}")
    L.append("")

    # ---- 性能 ----
    L.append("## Performance\n")
    for k, v in stats["performance"].items():
        L.append(f"- {k}: {v}")
    L.append("")

    # ---- Notes ----
    L.append("## Notes\n")
    for n in stats["notes"]:
        L.append(f"- {n}")
    L.append("")

    return "\n".join(L)


def main() -> None:
    if os.environ.get("KDBD_RERANKER_SMOKE") != "1":
        print(
            "SKIP: set KDBD_RERANKER_SMOKE=1 (plus HF_ENDPOINT/HF_HUB_DISABLE_XET/"
            "KMP_DUPLICATE_LIB_OK) to run the real BGE-M3 reranker benchmark."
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
