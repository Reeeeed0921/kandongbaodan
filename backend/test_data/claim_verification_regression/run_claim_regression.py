"""Phase 9.7 — 18-claim Claim Verification Regression（真实 DeepSeek + SiliconFlow）。

链路（严格复用现有架构，禁止 mock）：
    claim
      → HybridRetriever.retrieve(hybrid, top_k=10)         # 候选 Top10
      → SiliconFlow Reranker.rerank(top_k=5)               # 最终 Top5
      → EvidenceBuilder → EvidencePack (E1..En)
      → DeepSeekClaimVerificationGenerator                 # 真实 LLM 结构化核查
      → 后端 verdict 一致性 + citation 安全映射

gated：需要环境变量 DEEPSEEK_API_KEY（真实核查，缺则 fail-fast，禁止 mock）；
        SILICONFLOW_API_KEY 缺失时 reranker 走 RRF fallback（会明确标记）。

输出 claim_verification_results.json（Layer A evidence + Layer B verdict + 安全指标 + per-case）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

# __file__ = <backend>/test_data/claim_verification_regression/run_claim_regression.py
# parents[0]=claim_verification_regression, parents[1]=test_data, parents[2]=backend root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# Apple Silicon / conda：faiss(milvus-lite) 与 torch/paddle 各链接一份 libomp，
# 同一进程先后初始化会触发 OMP Error #15 abort。必须在加载任何模型前设置。
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

from app.config import settings  # noqa: E402
from app.evidence.builder import build_evidence_pack  # noqa: E402
from app.llm.claim_deepseek import DeepSeekClaimVerificationGenerator  # noqa: E402
from app.services.policy_ingestion import PolicyIngestionService  # noqa: E402
from app.services.retrieval_pipeline import build_retrieval_pipeline  # noqa: E402

REGRESSION_DIR = Path(__file__).resolve().parent
MPR_DIR = ROOT / "test_data" / "multi_policy_regression"
PDF_DIR = MPR_DIR / "pdfs"
MANIFEST = MPR_DIR / "manifest.json"
CLAIMS_FILE = REGRESSION_DIR / "claims.json"
OUT_JSON = REGRESSION_DIR / "claim_verification_results.json"

# 需要「至少一条 citation」的 verdict（与 claim.py VERDICTS_REQUIRING_CITATION 一致）
VERDICTS_REQUIRING_EVIDENCE = {
    "supported",
    "supported_with_conditions",
    "partially_supported",
    "contradicted",
    "unclear",
}

# 安全指标判定（item F）
FALSE_SUPPORT_GOLD = {"contradicted", "not_found", "unclear"}


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def ingest_all(manifest: list[dict]) -> dict[str, str]:
    """把 6 份 PDF 重新 ingestion（upload 落盘 + parse→chunk→index），返回 case_id→policy_id。"""
    svc = PolicyIngestionService()
    mapping: dict[str, str] = {}
    for c in manifest:
        pid = str(uuid.uuid4())
        src = PDF_DIR / c["filename"]
        dst = Path(settings.uploads_dir) / pid / "original.pdf"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        t0 = time.time()
        svc.ingest(pid)
        mapping[c["case_id"]] = pid
        print(f"  ingested {c['case_id']} -> {pid} ({time.time() - t0:.1f}s)", flush=True)
    return mapping


def load_chunks(pid: str) -> list[dict]:
    p = ROOT / "data" / "parsed" / pid / "chunks.json"
    return json.load(open(p))["chunks"]


def resolve_gold(pid: str, pages: list[int], anchors: list[str]) -> list[str]:
    """section/page/anchor → 当前 chunk_id（不写死 chunk_id，随 chunking 变化自动 resolve）。"""
    if not pages or not anchors:
        return []
    chunks = load_chunks(pid)
    lo, hi = min(pages), max(pages)
    rel = []
    for c in chunks:
        if c["page_start"] <= hi and c["page_end"] >= lo:
            t = norm(c["text"])
            if any(norm(a) in t for a in anchors):
                rel.append(c["chunk_id"])
    return rel


def _evidence_metrics(top5_chunks: list[str], gold: list[str]) -> dict:
    if not gold:
        return {"hit@1": None, "hit@3": None, "hit@5": None, "recall@5": None, "first_rank": None}
    rank = None
    for i, cid in enumerate(top5_chunks, start=1):
        if cid in gold:
            rank = i
            break
    return {
        "hit@1": int(rank == 1),
        "hit@3": int(rank is not None and rank <= 3),
        "hit@5": int(rank is not None and rank <= 5),
        "recall@5": round(len(set(top5_chunks) & set(gold)) / max(1, len(gold)), 4),
        "first_rank": rank,
    }


def _agg_evidence(rows: list[dict]) -> dict:
    rs = [r["evidence_metrics"] for r in rows if r["evidence_metrics"]["hit@1"] is not None]
    n = len(rs) or 1
    return {
        "n_with_gold": len(rs),
        "hit@1": round(sum(r["hit@1"] for r in rs) / n, 4),
        "hit@3": round(sum(r["hit@3"] for r in rs) / n, 4),
        "hit@5": round(sum(r["hit@5"] for r in rs) / n, 4),
        "recall@5": round(sum(r["recall@5"] for r in rs) / n, 4),
    }


def main() -> int:
    has_ds = bool(os.getenv("DEEPSEEK_API_KEY"))
    has_sf = bool(os.getenv("SILICONFLOW_API_KEY"))
    print(f"DEEPSEEK_API_KEY:    {'present' if has_ds else 'MISSING'}")
    print(f"SILICONFLOW_API_KEY: {'present' if has_sf else 'MISSING (reranker→RRF fallback)'}")
    if not has_ds:
        print("FATAL: 真实核查需要 DEEPSEEK_API_KEY，禁止 mock。请在你的 shell 设置后重跑。")
        return 1

    manifest = json.load(open(MANIFEST))
    claims = json.load(open(CLAIMS_FILE))["claims"]

    print("\n== 1. 重新 ingestion 6 份保单 ==", flush=True)
    case_to_pid = ingest_all(manifest)

    retrieval = build_retrieval_pipeline()
    generator = DeepSeekClaimVerificationGenerator()

    print("\n== 2. 跑 18 条 claim ==", flush=True)
    rows: list[dict] = []
    for c in claims:
        pid = case_to_pid[c["case_id"]]
        gold = resolve_gold(pid, c["expected_pages"], c["evidence_anchors"])

        # ---- Layer A：候选 Top10 + 重排 Top5 + EvidencePack ----
        candidates = retrieval.retrieve(pid, c["claim"], top_k=10, mode="hybrid")
        reranked = retrieval.retrieve_reranked(pid, c["claim"], mode="hybrid", top_k=5)
        pack = build_evidence_pack(pid, c["claim"], reranked)

        cand10 = [r.chunk_id for r in candidates]
        top5_chunks = [e.chunk_id for e in pack.evidences]
        evidence_ids = [e.evidence_id for e in pack.evidences]
        em = _evidence_metrics(top5_chunks, gold)

        # ---- Layer B：真实 DeepSeek 核查 ----
        before_calls = generator.llm_call_count
        before_retries = generator.structured_retry_count
        t0 = time.time()
        result = None
        gen_error = None
        try:
            result = generator.verify(c["claim"], pack)
        except Exception as exc:  # noqa: BLE001 - 记录失败类型，不中断整轮
            gen_error = str(exc)
        latency = round(time.time() - t0, 3)

        pred_verdict = result.verdict.value if result else None
        pred_claim_type = result.claim_type.value if result else None

        # ---- Citation validity（item E）----
        cited_chunks = [ct.chunk_id for ct in (result.citations if result else [])]
        structural_valid = True
        if result:
            ev_by_chunk = {e.chunk_id: e for e in pack.evidences}
            for ct in result.citations:
                ev = ev_by_chunk.get(ct.chunk_id)
                if ev is None or ct.page_start != ev.page_start or ct.page_end != ev.page_end:
                    structural_valid = False
        citation_hits_gold = bool(gold and set(cited_chunks) & set(gold))
        needs_citation = c["expected_verdict"] in VERDICTS_REQUIRING_EVIDENCE
        has_required_citation = (
            bool(result and result.citations) if needs_citation else None
        )

        # ---- 安全指标（item F）----
        false_contradiction = (
            c["expected_verdict"] != "contradicted" and pred_verdict == "contradicted"
        )
        false_support = (
            c["expected_verdict"] in FALSE_SUPPORT_GOLD and pred_verdict == "supported"
        )
        conditional_flattening = (
            c["expected_verdict"] == "supported_with_conditions"
            and pred_verdict == "supported"
        )

        rows.append(
            {
                "id": c["id"],
                "case_id": c["case_id"],
                "policy_id": pid,
                "claim": c["claim"],
                "gold_verdict": c["expected_verdict"],
                "pred_verdict": pred_verdict,
                "gold_claim_type": c["claim_type"],
                "pred_claim_type": pred_claim_type,
                "gold_section": c["expected_section"],
                "gold_pages": c["expected_pages"],
                "gold_chunks": gold,
                "candidate_top10": cand10,
                "gold_in_top10": int(bool(gold and set(cand10) & set(gold))),
                "evidence_ids": evidence_ids,
                "top5_chunks": top5_chunks,
                "evidence_metrics": em,
                "citation_chunks": cited_chunks,
                "citation_structural_valid": structural_valid,
                "citation_hits_gold": citation_hits_gold,
                "has_required_citation": has_required_citation,
                "verdict_match": int(pred_verdict == c["expected_verdict"]),
                "claim_type_match": int(pred_claim_type == c["claim_type"]),
                "false_contradiction": false_contradiction,
                "false_support": false_support,
                "conditional_flattening": conditional_flattening,
                "llm_latency_s": latency,
                "llm_call_count": generator.llm_call_count - before_calls,
                "structured_retry_count": generator.structured_retry_count - before_retries,
                "generator_error": gen_error,
                "notes": c.get("notes", ""),
            }
        )
        print(
            f"[{c['id']}] gold={c['expected_verdict']:>24} pred={str(pred_verdict):>24} "
            f"ev_hit={em['first_rank']} ct_match={rows[-1]['claim_type_match']} "
            f"err={gen_error}",
            flush=True,
        )

    # ---- 汇总 ----
    n = len(rows) or 1
    verdict_acc = round(sum(r["verdict_match"] for r in rows) / n, 4)
    ctype_acc = round(sum(r["claim_type_match"] for r in rows) / n, 4)

    # per-verdict confusion
    confusion: dict[str, dict[str, int]] = {}
    for r in rows:
        g = r["gold_verdict"]
        p = r["pred_verdict"] or "(generation_failed)"
        confusion.setdefault(g, {}).setdefault(p, 0)
        confusion[g][p] += 1

    out = {
        "meta": {
            "phase": "9.7",
            "note": "真实 DeepSeek + SiliconFlow，禁止 mock；缺 DEEPSEEK_API_KEY 时脚本 fail-fast 不产出结果。",
            "api_key_present": has_ds,
            "siliconflow_key_present": has_sf,
        },
        "layer_a_evidence": _agg_evidence(rows),
        "layer_b_verification": {
            "n": len(rows),
            "verdict_accuracy": verdict_acc,
            "claim_type_accuracy": ctype_acc,
            "citation_structural_invalid_count": sum(
                1 for r in rows if r["citation_structural_valid"] is False
            ),
            "citation_hits_gold_count": sum(
                1 for r in rows if r["citation_hits_gold"]
            ),
            "citation_hits_gold_of_eligible": sum(
                1 for r in rows if r["citation_hits_gold"]
            )
            / max(1, sum(1 for r in rows if r["gold_chunks"])),
            "confusion": confusion,
        },
        "safety": {
            "false_contradiction_count": sum(
                1 for r in rows if r["false_contradiction"]
            ),
            "false_support_count": sum(1 for r in rows if r["false_support"]),
            "conditional_flattening_count": sum(
                1 for r in rows if r["conditional_flattening"]
            ),
        },
        "observability": {
            "generation_failure_count": sum(
                1 for r in rows if r["pred_verdict"] is None
            ),
            "structured_retry_count": sum(
                r["structured_retry_count"] for r in rows
            ),
            "timeout_count": sum(
                1 for r in rows if (r["generator_error"] and "timeout" in r["generator_error"].lower())
            ),
            "total_llm_calls": sum(r["llm_call_count"] for r in rows),
        },
        "rows": rows,
    }

    json.dump(out, open(OUT_JSON, "w"), ensure_ascii=False, indent=2)

    print("\n===== Layer A — Evidence =====")
    print(json.dumps(out["layer_a_evidence"], ensure_ascii=False))
    print("\n===== Layer B — Verification =====")
    print(json.dumps(out["layer_b_verification"], ensure_ascii=False))
    print("\n===== Safety =====")
    print(json.dumps(out["safety"], ensure_ascii=False))
    print("\n===== Observability =====")
    print(json.dumps(out["observability"], ensure_ascii=False))
    print(f"\n-> {OUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
