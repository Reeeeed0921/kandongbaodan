"""Phase 9.6 — 18-query Reranker Benchmark：A Dense / B LocalBGE / C SiliconFlow。

复用 Phase 9.5 完全相同的 6 policies / 18 queries / gold（不修改 query/gold/chunking/
embedding/Milvus/RRF/candidate_k）。

进程内直接调用 Retriever + Reranker（不经 HTTP），以便：
- 规避 Phase 9.5 中 local reranker 触发的 180s HTTP 超时，让 B 完整跑完 18 题
- 干净地测量 cloud reranker 真实延迟（P50/P95/max）

C（SiliconFlow）需要环境变量 SILICONFLOW_API_KEY；缺失时 reranker 走 RRF fallback，
脚本会明确标记 fallback，绝不把 fallback 结果当作云端结果汇报。
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

# __file__ = <backend>/test_data/multi_policy_regression/run_reranker_benchmark.py
# parents[0]=multi_policy_regression, parents[1]=test_data, parents[2]=backend root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.embeddings.hybrid_embedding_engine import build_hybrid_embedding_engine  # noqa: E402
from app.reranking.factory import build_reranker  # noqa: E402
from app.retrieval.retriever import HybridRetriever  # noqa: E402
from app.vector_store.milvus_store import HybridMilvusStore  # noqa: E402

# ---- 与 Phase 9.5 完全相同的 policies / questions / gold ----
POLICIES = {
    "cpic": ("327f4cc3-dc94-4190-a3f1-a8633fbee4b1", "中国太平洋人寿 · 金典人生重大疾病保险"),
    "chinalife_9p": ("b6f7f9fe-ac83-44da-8114-8c20297167a0", "中国人寿 · 国寿重大疾病保险(政保合作版)(A款)"),
    "chinalife_41p": ("0f1eae65-2c22-4047-8915-19c8b7d1b8b1", "中国人寿 · 国寿康宁相伴重大疾病保险"),
    "nci": ("1236b1c3-54b6-4397-a0f2-4897d34ef248", "新华人寿 · 粤港澳大湾区深圳专属一年期重大疾病保险"),
    "taikang": ("64d23189-ff99-4f8a-9d7e-49723fcecc25", "泰康人寿 · 安心有约高端医疗保险"),
    "pingan": ("06111b28-f84c-4a08-a929-68025a547330", "中国平安 · 恒耀金生年金保险(分红型)"),
}

QUESTIONS = [
    {"policy":"cpic","qid":"cpic-Q1","query":"犹豫期是多少天？","level":"direct","pages":[2],"anchors":["15日的犹豫期"]},
    {"policy":"cpic","qid":"cpic-Q2","query":"这份保险一份要多少钱？","level":"colloquial","pages":[2],"anchors":["每份为人民币10,000元"]},
    {"policy":"cpic","qid":"cpic-Q3","query":"得了特定疾病，除了重疾金之外还能额外赔多少？","level":"detail","pages":[3,4],"anchors":["特定疾病额外给付保险金"]},
    {"policy":"chinalife_9p","qid":"cl9p-Q1","query":"这份保险的保险期间是多久？","level":"direct","pages":[1],"anchors":["保险期间为一年"]},
    {"policy":"chinalife_9p","qid":"cl9p-Q2","query":"今年到期了，明年还能接着保吗？","level":"colloquial","pages":[1],"anchors":["不保证续保"]},
    {"policy":"chinalife_9p","qid":"cl9p-Q3","query":"这份保险一共保多少种重大疾病？","level":"detail","pages":[1],"anchors":["共计三十种"]},
    {"policy":"chinalife_41p","qid":"cl41-Q1","query":"这份保险一共保多少种重大疾病？","level":"direct","pages":[1],"anchors":["共计一百二十种"]},
    {"policy":"chinalife_41p","qid":"cl41-Q2","query":"确诊重疾之后，保险公司怎么给钱？","level":"colloquial","pages":[28,29],"anchors":["重大疾病保险金"]},
    {"policy":"chinalife_41p","qid":"cl41-Q3","query":"基本保险金额是怎么确定的？","level":"detail","pages":[1],"anchors":["基本保险金额"]},
    {"policy":"nci","qid":"nci-Q1","query":"这份保险的等待期是多少天？","level":"direct","pages":[1],"anchors":["90日"]},
    {"policy":"nci","qid":"nci-Q2","query":"刚买没多久就查出重疾，能赔吗？","level":"colloquial","pages":[1],"anchors":["等待期"]},
    {"policy":"nci","qid":"nci-Q3","query":"哪些情况下保险公司不赔？","level":"detail","pages":[3],"anchors":["责任免除"]},
    {"policy":"taikang","qid":"tk-Q1","query":"这份医疗险的保险期间是多久？","level":"direct","pages":[3],"anchors":["保险期间"]},
    {"policy":"taikang","qid":"tk-Q2","query":"今年到期了，明年还能续保吗？","level":"colloquial","pages":[3],"anchors":["不保证续保"]},
    {"policy":"taikang","qid":"tk-Q3","query":"什么是预授权？哪些治疗需要先申请预授权？","level":"detail","pages":[4],"anchors":["预授权"]},
    {"policy":"pingan","qid":"pa-Q1","query":"这份年金的犹豫期是多久？","level":"direct","pages":[5,6],"anchors":["20日的犹豫期"]},
    {"policy":"pingan","qid":"pa-Q2","query":"买了之后每年能领到多少钱？","level":"colloquial","pages":[2,3],"anchors":["生存保险金"]},
    {"policy":"pingan","qid":"pa-Q3","query":"特别生存保险金是多少？什么时候能领？","level":"detail","pages":[2,3],"anchors":["特别生存保险金"]},
]

# Phase 9.5 中 local reranker 超时的 6 题 + cpic-Q2（dense rank1 被降权）
TRACK_TIMEOUT_QIDS = {"tk-Q1", "tk-Q2", "tk-Q3", "pa-Q1", "pa-Q2", "pa-Q3"}
TRACK_CPIC_Q2 = "cpic-Q2"


def norm(s: str) -> str:
    import re
    return re.sub(r"\s+", "", s)


def resolve_gold(pid: str, pages, anchors):
    p = ROOT / "data" / "parsed" / pid / "chunks.json"
    chunks = json.load(open(p))["chunks"]
    rel = []
    for c in chunks:
        if c["page_start"] <= max(pages) and c["page_end"] >= min(pages):
            t = norm(c["text"])
            if any(norm(a) in t for a in anchors):
                rel.append(c["chunk_id"])
    return rel


def metrics(ranked_ids, relevant_ids):
    rr = None
    for i, cid in enumerate(ranked_ids, start=1):
        if cid in relevant_ids:
            rr = i
            break
    mrr = 1.0 / rr if rr else 0.0
    recall5 = len(set(ranked_ids[:5]) & set(relevant_ids)) / max(1, len(relevant_ids))
    return {
        "hit@1": 1 if rr == 1 else 0,
        "hit@3": 1 if (rr and rr <= 3) else 0,
        "hit@5": 1 if (rr and rr <= 5) else 0,
        "mrr": round(mrr, 4),
        "recall@5": round(recall5, 4),
        "first_rank": rr,
    }


def agg(rows):
    n = len(rows) or 1
    return {
        "n": len(rows),
        "hit@1": round(sum(r["hit@1"] for r in rows) / n, 3),
        "hit@3": round(sum(r["hit@3"] for r in rows) / n, 3),
        "hit@5": round(sum(r["hit@5"] for r in rows) / n, 3),
        "mrr": round(sum(r["mrr"] for r in rows) / n, 3),
        "recall@5": round(sum(r["recall@5"] for r in rows) / n, 3),
    }


def main():
    has_key = bool(os.getenv("SILICONFLOW_API_KEY"))
    print(f"SILICONFLOW_API_KEY present: {has_key}", flush=True)

    engine = build_hybrid_embedding_engine()
    store = HybridMilvusStore()
    retriever = HybridRetriever(engine, store)

    local = build_reranker("local_bge")
    cloud = build_reranker("siliconflow")

    rows = []
    cloud_latencies = []

    for q in QUESTIONS:
        pid, _ = POLICIES[q["policy"]]
        rel = resolve_gold(pid, q["pages"], q["anchors"])
        row = {"qid": q["qid"], "policy": q["policy"], "query": q["query"], "gold": len(rel)}

        # A: Dense Top10
        dense = retriever.retrieve(pid, q["query"], top_k=10, mode="dense")
        row["A_dense"] = metrics([r.chunk_id for r in dense], rel)

        # 候选：Hybrid Top10（三种 reranker 共用，保证候选集一致）
        cands = retriever.retrieve(pid, q["query"], top_k=settings.reranker_candidate_k, mode="hybrid")

        # B: Local BGE
        t0 = time.perf_counter()
        out_local = local.rerank(q["query"], cands, top_k=5)
        row["B_local_latency_s"] = round(time.perf_counter() - t0, 3)
        row["B_local"] = metrics([r.chunk_id for r in out_local], rel)

        # C: SiliconFlow
        t0 = time.perf_counter()
        out_cloud = cloud.rerank(q["query"], cands, top_k=5)
        lat = time.perf_counter() - t0
        cloud_latencies.append(lat)
        row["C_cloud_latency_s"] = round(lat, 3)
        row["C_cloud"] = metrics([r.chunk_id for r in out_cloud], rel)
        row["C_fallback"] = cloud.reranker_fallback
        row["C_last_error"] = cloud.last_error
        row["C_http_status"] = cloud.last_http_status

        print(
            f"[{q['qid']}] A={row['A_dense']['first_rank']} "
            f"B={row['B_local']['first_rank']}({row['B_local_latency_s']}s) "
            f"C={row['C_cloud']['first_rank']}({row['C_cloud_latency_s']}s)"
            f"{' FALLBACK' if row['C_fallback'] else ''}",
            flush=True,
        )
        rows.append(row)

    # 汇总
    out = {
        "A_dense": agg([r["A_dense"] for r in rows]),
        "B_local": agg([r["B_local"] for r in rows]),
        "C_cloud": agg([r["C_cloud"] for r in rows]),
        "cloud_latency": {},
        "cloud_observability": {
            "api_key_present": has_key,
            "fallback_count": cloud.fallback_count,
            "call_count": cloud.call_count,
            "http_error_count": sum(
                1 for r in rows if (r["C_http_status"] and r["C_http_status"] >= 400)
            ),
            "timeout_count": sum(
                1 for r in rows if "timeout" in (r["C_last_error"] or "")
            ),
        },
        "per_policy": {},
        "tracked_queries": {},
        "rows": rows,
    }

    if cloud_latencies:
        srt = sorted(cloud_latencies)
        out["cloud_latency"] = {
            "avg": round(statistics.mean(srt), 3),
            "p50": round(srt[len(srt) // 2], 3),
            "p95": round(srt[min(len(srt) - 1, int(len(srt) * 0.95))], 3),
            "max": round(max(srt), 3),
            "min": round(min(srt), 3),
        }

    # 各 policy
    per = defaultdict(lambda: {"A": [], "B": [], "C": []})
    for r in rows:
        per[r["policy"]]["A"].append(r["A_dense"])
        per[r["policy"]]["B"].append(r["B_local"])
        per[r["policy"]]["C"].append(r["C_cloud"])
    for p, v in per.items():
        out["per_policy"][p] = {
            "product": POLICIES[p][1],
            "A_dense": agg(v["A"]),
            "B_local": agg(v["B"]),
            "C_cloud": agg(v["C"]),
        }

    # 特别追踪
    tracked = {}
    for r in rows:
        if r["qid"] in TRACK_TIMEOUT_QIDS or r["qid"] == TRACK_CPIC_Q2:
            tracked[r["qid"]] = {
                "note": "Phase9.5 local 超时题" if r["qid"] in TRACK_TIMEOUT_QIDS else "dense rank1 被 local 降权",
                "A_dense_rank": r["A_dense"]["first_rank"],
                "B_local_rank": r["B_local"]["first_rank"],
                "C_cloud_rank": r["C_cloud"]["first_rank"],
                "C_fallback": r["C_fallback"],
                "C_latency_s": r["C_cloud_latency_s"],
            }
    out["tracked_queries"] = tracked

    path = ROOT / "test_data" / "multi_policy_regression" / "reranker_benchmark_results.json"
    json.dump(out, open(path, "w"), ensure_ascii=False, indent=2)

    print("\n===== 汇总 =====")
    for k in ["A_dense", "B_local", "C_cloud"]:
        m = out[k]
        print(f"{k}: n={m['n']} Hit@1={m['hit@1']} Hit@3={m['hit@3']} Hit@5={m['hit@5']} MRR={m['mrr']} Recall@5={m['recall@5']}")
    print(f"cloud latency: {out['cloud_latency']}")
    print(f"cloud observability: {out['cloud_observability']}")
    print(f"\n-> {path}")


if __name__ == "__main__":
    main()
