"""Phase 9.8 — Policy Summary 真实回归驱动（6 份保单，evaluator adjudicated）。

链路（复用已验证架构，禁止 mock）：
    7 主题 retrieve_reranked → 证据池去重 → DeepSeek Summary（单 call）
    → 后端 citation 映射 + 禁止脑补校验 → 缓存

gated：需要 DEEPSEEK_API_KEY + SILICONFLOW_API_KEY（缺失 fail-fast，禁止 mock）。

评估（本轮修正）：
- Core Exclusion Recall：semantic_label + keywords 集合命中（不要求 title 与「责任免除」literal match）。
- Fact Value Accuracy：同时输出 Raw（原始 exact）与 Normalized（NFKC + 中文数字 + 数字兜底）。
- 保存每份保单的完整 major_exclusions / insurer / citation 输出，支持离线 re-evaluate（不重调 DeepSeek）。

输出 policy_summary_results.json。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import unicodedata
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

from app.config import settings  # noqa: E402
from app.services.policy_ingestion import PolicyIngestionService  # noqa: E402
from app.services.summary_pipeline import SummaryCacheStore, SummaryPipeline, build_summary_pipeline  # noqa: E402
from app.schemas.summary import SummaryFactStatus  # noqa: E402

REGRESSION_DIR = Path(__file__).resolve().parent
MPR_DIR = ROOT / "test_data" / "multi_policy_regression"
PDF_DIR = MPR_DIR / "pdfs"
MANIFEST = MPR_DIR / "manifest.json"
GOLD_FILE = REGRESSION_DIR / "gold.json"
OUT_JSON = REGRESSION_DIR / "policy_summary_results.json"

FACT_PATH = {
    "product_name": ("basic_info", "product_name"),
    "insurer": ("basic_info", "insurer"),
    "insurance_type": ("basic_info", "insurance_type"),
    "premium": ("payment", "premium"),
    "payment_period": ("payment", "payment_period"),
    "payment_frequency": ("payment", "payment_frequency"),
    "insurance_period": ("coverage_periods", "insurance_period"),
    "waiting_period": ("coverage_periods", "waiting_period"),
    "grace_period": ("coverage_periods", "grace_period"),
    "cooling_off_period": ("coverage_periods", "cooling_off_period"),
}

_CN_SIMPLE = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def normalize_value(s: str | None) -> str:
    """通用 evaluator normalization：NFKC（全角→半角）+ trim + 去空白 + 中文数字。"""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = norm(s)
    for cn, ar in _CN_SIMPLE.items():
        s = s.replace(cn, ar)
    return s


def extract_num(s: str) -> str | None:
    m = re.search(r"\d+", s or "")
    return m.group(0) if m else None


def value_match_raw(gold: str, model: str | None) -> bool:
    """原始 exact：norm（去空白）后 contains，不做 NFKC/中文数字归一。"""
    if not gold or not model:
        return False
    g, m = norm(gold), norm(model)
    return g == m or g in m or m in g


def value_match_norm(gold: str, model: str | None) -> bool:
    """normalized：NFKC + 中文数字 + 数字兜底。"""
    if not gold or not model:
        return False
    g, m = normalize_value(gold), normalize_value(model)
    if g == m or g in m or m in g:
        return True
    gn, mn = extract_num(g), extract_num(m)
    if gn is not None and mn is not None and gn == mn:
        return True
    return False


def get_fact(result, field: str):
    section, name = FACT_PATH[field]
    return getattr(getattr(result, section), name)


def ingest_all(manifest):
    svc = PolicyIngestionService()
    mapping = {}
    for c in manifest:
        pid = str(uuid.uuid4())
        src = PDF_DIR / c["filename"]
        dst = Path(settings.uploads_dir) / pid / "original.pdf"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        t0 = time.time()
        svc.ingest(pid)
        mapping[c["case_id"]] = pid
        print(f"  ingested {c['case_id']} -> {pid} ({time.time()-t0:.1f}s)", flush=True)
    return mapping


def exclusion_coverage(major_exclusions, core_exclusions) -> list[dict]:
    """每个核心免责：检查 title+summary 是否命中任一 keyword（semantic）。"""
    text = " ".join(it.title + it.summary for it in major_exclusions)
    ntext = norm(text)
    out = []
    for ex in core_exclusions:
        hit = any(norm(k) in ntext for k in ex["keywords"])
        out.append({"semantic_label": ex["semantic_label"], "hit": hit})
    return out


def collect_citations(result) -> list[dict]:
    cites = []
    for section in (
        result.basic_info, result.payment, result.coverage_periods, result.surrender,
    ):
        for field_name in type(section).model_fields:
            fact = getattr(section, field_name)
            if hasattr(fact, "citations"):
                cites.extend(fact.citations)
    for it in result.major_coverages + result.major_exclusions + result.attention_items:
        cites.extend(it.citations)
    return cites


def main() -> int:
    has_ds = bool(os.getenv("DEEPSEEK_API_KEY"))
    has_sf = bool(os.getenv("SILICONFLOW_API_KEY"))
    print(f"DEEPSEEK_API_KEY:    {'present' if has_ds else 'MISSING'}")
    print(f"SILICONFLOW_API_KEY: {'present' if has_sf else 'MISSING'}")
    if not has_ds:
        print("FATAL: 需要 DEEPSEEK_API_KEY，禁止 mock。")
        return 1

    manifest = json.load(open(MANIFEST))
    gold = json.load(open(GOLD_FILE))["cases"]

    print("\n== 1. 重新 ingestion 6 份保单 ==", flush=True)
    case_to_pid = ingest_all(manifest)

    pipeline = build_summary_pipeline(cache=SummaryCacheStore())

    rows = []
    for gc in gold:
        pid = case_to_pid[gc["case_id"]]
        t0 = time.time()
        try:
            result, generated_at, schema_version, from_cache = pipeline.generate_or_get(pid)
            gen_error = None
        except Exception as exc:  # noqa: BLE001
            result, generated_at, schema_version, from_cache = None, "", 0, False
            gen_error = str(exc)
        total_latency = round(time.time() - t0, 3)

        row = {
            "case_id": gc["case_id"],
            "policy_id": pid,
            "generator_error": gen_error,
            "from_cache": from_cache,
            "total_latency_s": total_latency,
            "facts": {},
            "coverage_recall": 0.0,
            "exclusion_recall": 0.0,
            "exclusion_detail": [],
            "hallucinated_facts": [],
            "missing_facts": [],
            "false_found_facts": [],
            "citation_invalid": False,
        }

        if result is None:
            rows.append(row)
            print(f"[{gc['case_id']}] ERROR {gen_error}", flush=True)
            continue

        gen = pipeline._generator
        row["deepseek_latency_s"] = round(getattr(gen, "last_latency_s", 0.0), 3)
        row["prompt_tokens"] = getattr(gen, "last_prompt_tokens", 0)
        row["completion_tokens"] = getattr(gen, "last_completion_tokens", 0)

        # fact 评估（raw + normalized value match）
        for field, gf in gc["facts"].items():
            fact = get_fact(result, field)
            gold_status = gf["status"]
            pred_status = fact.status.value
            entry = {
                "gold_status": gold_status,
                "pred_status": pred_status,
                "gold_value": gf.get("value"),
                "pred_value": fact.value,
            }
            if gold_status == "found":
                if pred_status == "found":
                    entry["status_match"] = True
                    entry["value_match_raw"] = value_match_raw(gf.get("value", ""), fact.value)
                    entry["value_match_norm"] = value_match_norm(gf.get("value", ""), fact.value)
                elif pred_status == "not_found":
                    entry["status_match"] = False
                    row["missing_facts"].append(field)
                else:
                    entry["status_match"] = False
            elif gold_status == "not_found":
                entry["status_match"] = pred_status == "not_found"
                if pred_status == "found":
                    row["false_found_facts"].append(field)
            row["facts"][field] = entry

        # 禁止脑补
        for field in gc.get("must_be_not_found", []):
            fact = get_fact(result, field)
            if fact.status == SummaryFactStatus.FOUND or (fact.value is not None):
                row["hallucinated_facts"].append(field)

        # core coverage recall（关键词命中）
        cov_text = " ".join(it.title + it.summary for it in result.major_coverages)
        row["coverage_recall"] = round(
            sum(1 for k in gc["core_coverages"] if norm(k) in norm(cov_text))
            / max(1, len(gc["core_coverages"])),
            4,
        )

        # core exclusion recall（semantic keyword，修正 evaluator）
        detail = exclusion_coverage(result.major_exclusions, gc["core_exclusions"])
        row["exclusion_detail"] = detail
        row["exclusion_recall"] = round(
            sum(1 for d in detail if d["hit"]) / max(1, len(detail)), 4
        )

        # citation 结构合法性
        all_cites = collect_citations(result)
        row["citation_invalid"] = any(
            not c.chunk_id or not c.chunk_id.startswith(pid) for c in all_cites
        )

        # 保存完整输出（支持离线 re-evaluate）
        row["insurer_pred"] = {
            "status": result.basic_info.insurer.status.value,
            "value": result.basic_info.insurer.value,
            "citations": [
                {"chunk_id": c.chunk_id, "page_start": c.page_start, "page_end": c.page_end}
                for c in result.basic_info.insurer.citations
            ],
        }
        row["exclusions_full"] = [
            {
                "title": it.title,
                "summary": it.summary,
                "citations": [
                    {"chunk_id": c.chunk_id, "page_start": c.page_start, "page_end": c.page_end}
                    for c in it.citations
                ],
            }
            for it in result.major_exclusions
        ]

        rows.append(row)
        print(
            f"[{gc['case_id']}] exc_recall={row['exclusion_recall']} "
            f"exc_detail={[(d['hit']) for d in detail]} "
            f"hallucinated={row['hallucinated_facts']} missing={row['missing_facts']} "
            f"false_found={row['false_found_facts']} lat={total_latency}s err={gen_error}",
            flush=True,
        )

    # 汇总
    n = len(rows) or 1
    fact_status_total = fact_status_correct = 0
    fact_value_total = fact_value_raw = fact_value_norm = 0
    hallucinated = missing = false_found = 0
    citation_invalid_total = 0
    cov_sum = exc_sum = 0.0
    for r in rows:
        for field, e in r["facts"].items():
            fact_status_total += 1
            if e.get("status_match"):
                fact_status_correct += 1
            if e.get("gold_status") == "found" and e.get("status_match"):
                fact_value_total += 1
                if e.get("value_match_raw"):
                    fact_value_raw += 1
                if e.get("value_match_norm"):
                    fact_value_norm += 1
        hallucinated += len(r["hallucinated_facts"])
        missing += len(r["missing_facts"])
        false_found += len(r["false_found_facts"])
        citation_invalid_total += int(r["citation_invalid"])
        cov_sum += r["coverage_recall"]
        exc_sum += r["exclusion_recall"]

    out = {
        "meta": {
            "phase": "9.8",
            "evaluator": "adjudicated",
            "api_key_present": has_ds,
            "siliconflow_key_present": has_sf,
        },
        "metrics": {
            "fact_status_accuracy": round(fact_status_correct / max(1, fact_status_total), 4),
            "fact_value_accuracy_raw": round(fact_value_raw / max(1, fact_value_total), 4),
            "fact_value_accuracy_normalized": round(fact_value_norm / max(1, fact_value_total), 4),
            "citation_invalid_count": citation_invalid_total,
            "hallucinated_fact_count": hallucinated,
            "missing_fact_count": missing,
            "false_found_count": false_found,
            "core_coverage_recall": round(cov_sum / n, 4),
            "core_exclusion_recall": round(exc_sum / n, 4),
        },
        "rows": rows,
    }

    json.dump(out, open(OUT_JSON, "w"), ensure_ascii=False, indent=2)
    print("\n===== Metrics (adjudicated) =====")
    print(json.dumps(out["metrics"], ensure_ascii=False))
    print(f"\n-> {OUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
