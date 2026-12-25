#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成（并可重生成）看懂保单项目的 golden 回归测试文档。

本脚本只负责构造 test_data/golden_documents/ 下的派生文件与 expected 断言，
**不修改 original/ 下的官方原件**，也**不接触正式业务 data/ 目录**。

产出：
  golden_documents/pingan_1810/derived/pingan_1810_scanned.pdf
  golden_documents/pingan_1810/derived/pingan_1810_mixed.pdf
  golden_documents/pingan_1810/expected/metadata.json
  golden_documents/pingan_1810/expected/anchor_phrases.json

设计原则：
  - original 是公开官方 PDF，只读；派生文件全部由它自动生成，可随时重跑本脚本复现。
  - expected 中的 page_count / sha256 / anchor phrases 全部从真实文件实时抽取，
    不硬编码，避免“为了匹配预期而篡改真实文件”。
  - 选页（SCANNED_PAGES / MIXED_LAYOUT）是真实条款体页（含条款标题与正文），
    不使用任何自行编造的文字内容。

依赖：仅 pymupdf（conda 环境 kandongbaodan）。不涉及 paddleocr / RAG / LLM。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import argparse

import fitz  # pymupdf

# ---- 路径（脚本位于 backend/scripts/）-------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
BASE = os.path.join(BACKEND, "test_data", "golden_documents", "pingan_1810")
ORIGINAL = os.path.join(BASE, "original", "pingan_1810_original.pdf")
DERIVED = os.path.join(BASE, "derived")
EXPECTED = os.path.join(BASE, "expected")

DOCUMENT_ID = "pingan_1810"

# ---- 派生构造配置（均为真实页面索引，0-based）----------------------------
# 选真实条款体页：含「责任免除 / 现金价值 / 宽限期 / 重大疾病」等锚点。
SCANNED_PAGES: list[int] = [3, 4, 5]          # real pages 4,5,6 -> image-only
# mixed：native 页保留原生文本层，scanned 页 rasterize 成图片
MIXED_LAYOUT: list[tuple[str, int]] = [
    ("native", 3),   # real page 4，含 责任免除 / 重大疾病
    ("scanned", 5),  # real page 6，含 现金价值 / 宽限期
    ("native", 6),   # real page 7，含 现金价值 / 犹豫期
]
DPI = 200  # 与 app/config.py 的 ocr_dpi 一致，保证 OCR 可识别

# 候选锚点（仅在真实文本中出现的才写入 expected）
CANDIDATE_ANCHORS = [
    "犹豫期", "责任免除", "现金价值", "宽限期", "重大疾病",
    "等待期", "身故", "全残", "投保人", "被保险人",
]


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rasterize_page_to_pdf(src_doc, page_idx: int, out_path: str, dpi: int) -> None:
    """将单页 rasterize 成图片，再组成 image-only PDF（无原生文本层）。"""
    pg = src_doc[page_idx]
    pix = pg.get_pixmap(dpi=dpi)
    out = fitz.open()
    p = out.new_page(width=pix.width, height=pix.height)
    p.insert_image(p.rect, pixmap=pix)
    out.save(out_path)
    out.close()


def build_scanned(src_doc, page_count: int) -> str:
    out_path = os.path.join(DERIVED, "pingan_1810_scanned.pdf")
    out = fitz.open()
    for idx in SCANNED_PAGES:
        if idx >= page_count:
            raise ValueError(f"scanned 选页越界: {idx} >= page_count {page_count}")
        pg = src_doc[idx]
        pix = pg.get_pixmap(dpi=DPI)
        p = out.new_page(width=pix.width, height=pix.height)
        p.insert_image(p.rect, pixmap=pix)
    out.save(out_path)
    out.close()
    return out_path


def build_mixed(src_doc, page_count: int) -> str:
    out_path = os.path.join(DERIVED, "pingan_1810_mixed.pdf")
    out = fitz.open()
    for kind, idx in MIXED_LAYOUT:
        if idx >= page_count:
            raise ValueError(f"mixed 选页越界: {idx} >= page_count {page_count}")
        if kind == "native":
            out.insert_pdf(src_doc, from_page=idx, to_page=idx)
        else:  # scanned -> rasterize
            pix = src_doc[idx].get_pixmap(dpi=DPI)
            p = out.new_page(width=pix.width, height=pix.height)
            p.insert_image(p.rect, pixmap=pix)
    out.save(out_path)
    out.close()
    return out_path


def download_original() -> bool:
    """从官方 URL 重新获取原件（需网络）。失败返回 False，交由调用方提示手动下载。"""
    import urllib.request

    url = (
        "https://life.pingan.com/ilife-home/product/getPlanClausePdf"
        "?attachmentType=1&planCode=1810&versionNo=1810-1"
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
            " (KHTML, like Gecko) Chrome/120 Safari/537.36"
        ),
        "Referer": "https://life.pingan.com/",
    }
    os.makedirs(os.path.dirname(ORIGINAL), exist_ok=True)
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp, open(ORIGINAL, "wb") as f:
            f.write(resp.read())
    except Exception as exc:  # 反爬 / 网络受限等
        print(f"[WARN] 自动下载失败: {exc}\n请手动从官方 URL 下载并保存到 {ORIGINAL}", file=sys.stderr)
        return False
    return True


def main(allow_download: bool = False) -> int:
    if not os.path.isfile(ORIGINAL):
        if allow_download and download_original() and os.path.isfile(ORIGINAL):
            print("[OK] 已通过官方 URL 下载原件。")
        else:
            print(f"[ERROR] 未找到原始官方 PDF: {ORIGINAL}\n请先下载并放入 original/。", file=sys.stderr)
            return 2

    os.makedirs(DERIVED, exist_ok=True)
    os.makedirs(EXPECTED, exist_ok=True)

    sha = sha256_of(ORIGINAL)
    src = fitz.open(ORIGINAL)
    page_count = src.page_count

    # 全文档原生文本（用于 native_parse_anchors）
    full_text = "".join(src[i].get_text() for i in range(page_count))
    native_parse_anchors = [a for a in CANDIDATE_ANCHORS if a in full_text]

    # 被 rasterize 的页面集合（scanned + mixed 中的 scanned），用于 ocr_anchors
    raster_pages = set(SCANNED_PAGES) | {idx for k, idx in MIXED_LAYOUT if k == "scanned"}
    raster_text = "".join(src[i].get_text() for i in sorted(raster_pages))
    ocr_anchors = [a for a in CANDIDATE_ANCHORS if a in raster_text]

    scanned_path = build_scanned(src, page_count)
    mixed_path = build_mixed(src, page_count)
    src.close()

    metadata = {
        "document_id": DOCUMENT_ID,
        "company": "中国平安人寿保险股份有限公司",
        "product_name": "平安附加重疾豁免保险费（A）重大疾病保险",
        "plan_code": "1810",
        "version_no": "1810-1",
        "document_type": "insurance_clause",
        "source": "official_public_document",
        "source_url": (
            "https://life.pingan.com/ilife-home/product/getPlanClausePdf"
            "?attachmentType=1&planCode=1810&versionNo=1810-1"
        ),
        "is_public_official": True,
        "is_third_party_repost": False,
        "original_filename": "pingan_1810_original.pdf",
        "download_date": "2026-09-17",
        "expected_page_count": page_count,
        "sha256": sha,
        "allow_regenerate_derived": True,
        "derived_spec": {
            "scanned_pages": SCANNED_PAGES,
            "scanned_dpi": DPI,
            "mixed_layout": MIXED_LAYOUT,
            "mixed_dpi": DPI,
        },
        "note": "expected_page_count 取自真实文件实读数；若官方更新条款导致页数变化，以真实 PDF 为准并更新此值。",
    }
    anchors = {
        "native_parse_anchors": native_parse_anchors,
        "ocr_anchors": ocr_anchors,
        "note": "anchor phrases 均从真实官方 PDF 抽取确认存在，非硬编码臆造。",
    }
    with open(os.path.join(EXPECTED, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)
    with open(os.path.join(EXPECTED, "anchor_phrases.json"), "w", encoding="utf-8") as f:
        json.dump(anchors, f, ensure_ascii=False, indent=2)

    print("[OK] original sha256 :", sha)
    print("[OK] page_count      :", page_count)
    print("[OK] scanned ->", os.path.relpath(scanned_path, BACKEND))
    print("[OK] mixed   ->", os.path.relpath(mixed_path, BACKEND))
    print("[OK] native_parse_anchors:", native_parse_anchors)
    print("[OK] ocr_anchors       :", ocr_anchors)
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="生成看懂保单 golden 回归测试文档（派生 PDF + expected 断言）")
    ap.add_argument("--download", action="store_true",
                    help="original/ 缺失时从官方 URL 自动下载原件（需网络）")
    args = ap.parse_args()
    raise SystemExit(main(allow_download=args.download))
