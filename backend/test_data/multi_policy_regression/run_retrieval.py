"""Phase 9.5 检索回归：18 题 × (dense + hybrid_rerank)。

gold 解析：chunk 若 [page_start,page_end] 与 gold pages 有交集，且归一化文本包含任一 anchor，
则该 chunk 为 relevant。计算 Hit@1/3/5、MRR、Recall@5。
"""
import json, re, os, requests

BASE = "http://127.0.0.1:8000/api/v1/policies"
ROOT = os.path.dirname(os.path.abspath(__file__))

POLICIES = {
    "cpic": ("327f4cc3-dc94-4190-a3f1-a8633fbee4b1", "中国太平洋人寿 · 金典人生重大疾病保险"),
    "chinalife_9p": ("b6f7f9fe-ac83-44da-8114-8c20297167a0", "中国人寿 · 国寿重大疾病保险(政保合作版)(A款)"),
    "chinalife_41p": ("0f1eae65-2c22-4047-8915-19c8b7d1b8b1", "中国人寿 · 国寿康宁相伴重大疾病保险"),
    "nci": ("1236b1c3-54b6-4397-a0f2-4897d34ef248", "新华人寿 · 粤港澳大湾区深圳专属一年期重大疾病保险"),
    "taikang": ("64d23189-ff99-4f8a-9d7e-49723fcecc25", "泰康人寿 · 安心有约高端医疗保险"),
    "pingan": ("06111b28-f84c-4a08-a929-68025a547330", "中国平安 · 恒耀金生年金保险(分红型)"),
}

# 每份 3 问（Direct/Colloquial/Detail），gold: pages + anchors
QUESTIONS = [
    # cpic
    {"policy":"cpic","qid":"cpic-Q1","query":"犹豫期是多少天？","level":"direct","pages":[2],"anchors":["15日的犹豫期"]},
    {"policy":"cpic","qid":"cpic-Q2","query":"这份保险一份要多少钱？","level":"colloquial","pages":[2],"anchors":["每份为人民币10,000元"]},
    {"policy":"cpic","qid":"cpic-Q3","query":"得了特定疾病，除了重疾金之外还能额外赔多少？","level":"detail","pages":[3,4],"anchors":["特定疾病额外给付保险金"]},
    # chinalife 9p
    {"policy":"chinalife_9p","qid":"cl9p-Q1","query":"这份保险的保险期间是多久？","level":"direct","pages":[1],"anchors":["保险期间为一年"]},
    {"policy":"chinalife_9p","qid":"cl9p-Q2","query":"今年到期了，明年还能接着保吗？","level":"colloquial","pages":[1],"anchors":["不保证续保"]},
    {"policy":"chinalife_9p","qid":"cl9p-Q3","query":"这份保险一共保多少种重大疾病？","level":"detail","pages":[1],"anchors":["共计三十种"]},
    # chinalife 41p
    {"policy":"chinalife_41p","qid":"cl41-Q1","query":"这份保险一共保多少种重大疾病？","level":"direct","pages":[1],"anchors":["共计一百二十种"]},
    {"policy":"chinalife_41p","qid":"cl41-Q2","query":"确诊重疾之后，保险公司怎么给钱？","level":"colloquial","pages":[28,29],"anchors":["重大疾病保险金"]},
    {"policy":"chinalife_41p","qid":"cl41-Q3","query":"基本保险金额是怎么确定的？","level":"detail","pages":[1],"anchors":["基本保险金额"]},
    # nci
    {"policy":"nci","qid":"nci-Q1","query":"这份保险的等待期是多少天？","level":"direct","pages":[1],"anchors":["90日"]},
    {"policy":"nci","qid":"nci-Q2","query":"刚买没多久就查出重疾，能赔吗？","level":"colloquial","pages":[1],"anchors":["等待期"]},
    {"policy":"nci","qid":"nci-Q3","query":"哪些情况下保险公司不赔？","level":"detail","pages":[3],"anchors":["责任免除"]},
    # taikang
    {"policy":"taikang","qid":"tk-Q1","query":"这份医疗险的保险期间是多久？","level":"direct","pages":[3],"anchors":["保险期间"]},
    {"policy":"taikang","qid":"tk-Q2","query":"今年到期了，明年还能续保吗？","level":"colloquial","pages":[3],"anchors":["不保证续保"]},
    {"policy":"taikang","qid":"tk-Q3","query":"什么是预授权？哪些治疗需要先申请预授权？","level":"detail","pages":[4],"anchors":["预授权"]},
    # pingan
    {"policy":"pingan","qid":"pa-Q1","query":"这份年金的犹豫期是多久？","level":"direct","pages":[5,6],"anchors":["20日的犹豫期"]},
    {"policy":"pingan","qid":"pa-Q2","query":"买了之后每年能领到多少钱？","level":"colloquial","pages":[2,3],"anchors":["生存保险金"]},
    {"policy":"pingan","qid":"pa-Q3","query":"特别生存保险金是多少？什么时候能领？","level":"detail","pages":[2,3],"anchors":["特别生存保险金"]},
]

def norm(s):
    return re.sub(r"\s+", "", s)

def load_chunks(pid):
    d = json.load(open(os.path.join(ROOT, "..", "..", "data", "parsed", pid, "chunks.json")))
    return d["chunks"]

def resolve_gold(pid, pages, anchors):
    chunks = load_chunks(pid)
    rel = []
    for c in chunks:
        if c["page_start"] <= max(pages) and c["page_end"] >= min(pages):
            t = norm(c["text"])
            if any(norm(a) in t for a in anchors):
                rel.append(c["chunk_id"])
    return rel

def search(pid, query, mode, top_k):
    r = requests.post(f"{BASE}/{pid}/search", json={"query":query,"mode":mode,"top_k":top_k}, timeout=180)
    r.raise_for_status()
    return r.json()

def metrics(ranked_ids, relevant_ids):
    ranked = [x for x in ranked_ids if x in set(relevant_ids) or True]  # keep all
    # find first relevant rank (1-indexed)
    rr = None
    for i, cid in enumerate(ranked_ids):
        if cid in relevant_ids:
            rr = i+1; break
    mrr = 1.0/rr if rr else 0.0
    hit1 = 1 if rr is not None and rr <= 1 else 0
    hit3 = 1 if rr is not None and rr <= 3 else 0
    hit5 = 1 if rr is not None and rr <= 5 else 0
    recall5 = len(set(ranked_ids[:5]) & set(relevant_ids)) / max(1, len(relevant_ids))
    return {"mrr": round(mrr,4), "hit@1": hit1, "hit@3": hit3, "hit@5": hit5, "recall@5": round(recall5,4), "first_rank": rr}

def main():
    rows = []
    for q in QUESTIONS:
        pid = POLICIES[q["policy"]][0]
        rel = resolve_gold(pid, q["pages"], q["anchors"])
        row = {"qid": q["qid"], "policy": q["policy"], "query": q["query"], "level": q["level"],
               "gold_chunks": len(rel), "relevant_ids": rel}
        for mode, k in [("dense", 10), ("hybrid_rerank", 5)]:
            try:
                data = search(pid, q["query"], mode, k)
                res = data.get("results", [])
                ranked_ids = [x["chunk_id"] for x in res]
                row[mode] = metrics(ranked_ids, rel)
                row[mode]["returned_ids"] = ranked_ids
            except Exception as e:
                row[mode] = {"error": str(e)}
        rows.append(row)
        print(f"[{q['qid']}] rel={len(rel)} dense={row.get('dense',{}).get('first_rank')} rr={row.get('hybrid_rerank',{}).get('first_rank')}", flush=True)
    json.dump(rows, open(os.path.join(ROOT, "retrieval_results.json"), "w"), ensure_ascii=False, indent=2)
    # 汇总
    print("\n===== 汇总 =====")
    for mode in ["dense", "hybrid_rerank"]:
        ks = [m for m in [("hit@1",1),("hit@3",3),("hit@5",5),("recall@5",5)] if True]
        agg = {"hit@1":0,"hit@3":0,"hit@5":0,"recall@5":0.0,"mrr":0.0,"n":0}
        for row in rows:
            m = row.get(mode, {})
            if "first_rank" not in m: continue
            agg["n"] += 1
            agg["hit@1"] += m["hit@1"]; agg["hit@3"] += m["hit@3"]; agg["hit@5"] += m["hit@5"]
            agg["recall@5"] += m["recall@5"]; agg["mrr"] += m["mrr"]
        n = max(agg["n"],1)
        print(f"{mode}: n={agg['n']} Hit@1={agg['hit@1']/n:.3f} Hit@3={agg['hit@3']/n:.3f} Hit@5={agg['hit@5']/n:.3f} MRR={agg['mrr']/n:.3f} Recall@5={agg['recall@5']/n:.3f}")
    print("\n===== 各 policy 单独指标 (hybrid_rerank) =====")
    from collections import defaultdict
    per = defaultdict(lambda: {"hit@1":0,"hit@3":0,"hit@5":0,"mrr":0.0,"n":0})
    for row in rows:
        m = row.get("hybrid_rerank", {})
        if "first_rank" not in m: continue
        p = per[row["policy"]]; p["n"] += 1
        p["hit@1"]+=m["hit@1"]; p["hit@3"]+=m["hit@3"]; p["hit@5"]+=m["hit@5"]; p["mrr"]+=m["mrr"]
    for p, v in per.items():
        n=v["n"]
        print(f"{POLICIES[p][1]}: n={n} Hit@1={v['hit@1']/n:.2f} Hit@3={v['hit@3']/n:.2f} Hit@5={v['hit@5']/n:.2f} MRR={v['mrr']/n:.3f}")
    print("\nDONE")

if __name__ == "__main__":
    main()
