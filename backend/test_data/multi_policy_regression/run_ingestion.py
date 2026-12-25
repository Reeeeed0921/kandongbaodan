"""Phase 9.5 多保单回归 - ingestion 驱动。

对 manifest.json 中每份 PDF 依次执行：
  upload -> parse -> chunk -> index
记录每步的 HTTP 状态、耗时、关键字段，输出 ingestion_results.json。
"""
import json, os, sys, time
import requests

BASE = "http://127.0.0.1:8000/api/v1/policies"
ROOT = os.path.dirname(os.path.abspath(__file__))
PDF_DIR = os.path.join(ROOT, "pdfs")
MANIFEST = os.path.join(ROOT, "manifest.json")
OUT = os.path.join(ROOT, "ingestion_results.json")

def post_json(url, payload=None):
    return requests.post(url, json=payload or {}, timeout=180)

def main():
    manifest = json.load(open(MANIFEST))
    results = []
    for c in manifest:
        pdf_path = os.path.join(PDF_DIR, c["filename"])
        rec = {
            "case_id": c["case_id"],
            "filename": c["filename"],
            "product_name": c["product_name"],
            "steps": {},
        }
        print(f"\n===== {c['case_id']} =====", flush=True)
        # 1) upload
        t0 = time.time()
        with open(pdf_path, "rb") as f:
            r = requests.post(f"{BASE}/upload", files={"file": (c["filename"], f, "application/pdf")}, timeout=180)
        rec["steps"]["upload"] = {
            "http": r.status_code, "duration_s": round(time.time()-t0, 2),
            "response": r.json() if r.headers.get("content-type","").startswith("application/json") else r.text[:200],
        }
        print(f"  upload {r.status_code} {time.time()-t0:.2f}s", flush=True)
        if r.status_code != 200:
            rec["steps"]["upload"]["error"] = r.text[:300]
            results.append(rec); continue
        pid = r.json()["policy_id"]
        rec["policy_id"] = pid

        # 2) parse
        t0 = time.time()
        r = post_json(f"{BASE}/{pid}/parse")
        rec["steps"]["parse"] = {"http": r.status_code, "duration_s": round(time.time()-t0, 2), "response": r.json() if r.status_code==200 else r.text[:200]}
        print(f"  parse {r.status_code} {time.time()-t0:.2f}s", flush=True)

        # 3) chunk
        t0 = time.time()
        r = post_json(f"{BASE}/{pid}/chunk")
        rec["steps"]["chunk"] = {"http": r.status_code, "duration_s": round(time.time()-t0, 2), "response": r.json() if r.status_code==200 else r.text[:200]}
        print(f"  chunk {r.status_code} {time.time()-t0:.2f}s", flush=True)

        # 4) index (BGE-M3 + Milvus hybrid)
        t0 = time.time()
        r = post_json(f"{BASE}/{pid}/index")
        rec["steps"]["index"] = {"http": r.status_code, "duration_s": round(time.time()-t0, 2), "response": r.json() if r.status_code==200 else r.text[:200]}
        print(f"  index {r.status_code} {time.time()-t0:.2f}s", flush=True)

        results.append(rec)

    json.dump(results, open(OUT, "w"), ensure_ascii=False, indent=2)
    print(f"\nDONE -> {OUT}")

if __name__ == "__main__":
    main()
