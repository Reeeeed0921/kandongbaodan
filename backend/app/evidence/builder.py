"""Phase 8A — Evidence Builder + Context Renderer。

职责边界（来自 spec）：
- 输入：query + reranked RetrievalResult[]
- 输出：EvidencePack（稳定、可追溯、适合后续 LLM 输入）
- 不调用 Milvus / Embedding / Reranker / LLM
- 所有处理 deterministic

流程：
    1. 数据隔离校验（policy_id 必须一致，否则 fail fast）
    2. 质量守卫（过滤空文本 / 非法页码）
    3. 按 rerank_rank 排序（稳定）
    4. 去重（相同 chunk_id / 相同归一化文本）
    5. overlap 裁切（相邻证据首尾重复区域，消除 chunking overlap=120 的重复）
    6. 生成 Citation ID（E1/E2/...）
    7. context budget（先到条数上限，再到字符预算；必要时截断单条并标记 truncated）
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence

from app.config import get_settings
from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.retrieval import RerankedResult, RetrievalResult

_WS_RE = re.compile(r"\s+")


def _norm_text(text: str) -> str:
    """归一化：去掉所有空白并 strip，用于『完全相同』判定（不区分中英文空格）。"""
    return _WS_RE.sub("", text or "").strip()


def _extract_fields(r) -> dict:
    """从 RetrievalResult / RerankedResult 抽取统一字段，**不修改入参**。"""
    chunk_id = getattr(r, "chunk_id", "") or ""
    policy_id = getattr(r, "policy_id", "") or ""
    text = getattr(r, "text", "") or ""
    try:
        page_start = int(getattr(r, "page_start", 0) or 0)
    except (TypeError, ValueError):
        page_start = 0
    try:
        page_end = int(getattr(r, "page_end", 0) or 0)
    except (TypeError, ValueError):
        page_end = 0
    source_file = getattr(r, "source_file", "") or ""

    rerank_rank = getattr(r, "rerank_rank", None)
    if rerank_rank is None:
        rerank_rank = getattr(r, "rank", None)
    retrieval_rank = getattr(r, "retrieval_rank", None)
    if retrieval_rank is None:
        retrieval_rank = getattr(r, "rank", None)

    return {
        "chunk_id": chunk_id,
        "policy_id": policy_id,
        "text": text,
        "page_start": page_start,
        "page_end": page_end,
        "source_file": source_file,
        "rerank_rank": int(rerank_rank) if rerank_rank is not None else 2**31,
        "retrieval_rank": int(retrieval_rank) if retrieval_rank is not None else 2**31,
    }


def _is_valid_page_range(page_start: int, page_end: int) -> bool:
    """chunk schema 规定页码从 1 开始，跨页时 page_end > page_start。"""
    return page_start >= 1 and page_end >= page_start


def _trim_leading_overlap(prev_text: str, cur_text: str, threshold: int) -> str:
    """若 cur_text 开头与 prev_text 结尾存在 >= threshold 的相同子串，裁掉该重复区域。

    用于消除 character chunking 的 overlap=120 在相邻 chunk 间造成的重复。
    仅做（尾-首）精确匹配，deterministic，不做语义去重。
    """
    if threshold <= 0 or not prev_text or not cur_text:
        return cur_text
    hi = min(len(prev_text), len(cur_text))
    if hi < threshold:
        return cur_text
    # 从最长可能的重叠长度向下扫描，命中即返回裁切结果
    for k in range(hi, threshold - 1, -1):
        if prev_text.endswith(cur_text[:k]):
            return cur_text[k:]
    return cur_text


class EvidenceBuilder:
    """把重排结果整理成 EvidencePack。

    构造时可通过参数覆盖配置（测试用），否则回落到 app settings：
        rag_max_evidence_items / rag_max_context_characters / rag_overlap_trim_threshold
    """

    def __init__(
        self,
        max_evidence_items: Optional[int] = None,
        max_context_characters: Optional[int] = None,
        overlap_trim_threshold: Optional[int] = None,
    ) -> None:
        settings = get_settings()
        self.max_evidence_items = (
            max_evidence_items
            if max_evidence_items is not None
            else settings.rag_max_evidence_items
        )
        self.max_context_characters = (
            max_context_characters
            if max_context_characters is not None
            else settings.rag_max_context_characters
        )
        self.overlap_trim_threshold = (
            overlap_trim_threshold
            if overlap_trim_threshold is not None
            else settings.rag_overlap_trim_threshold
        )

    def build(
        self,
        policy_id: str,
        query: str,
        results: Sequence[RerankedResult | RetrievalResult],
    ) -> EvidencePack:
        if policy_id is None:
            raise ValueError("policy_id is required for EvidenceBuilder.build")

        # 1) 数据隔离校验：任何一条结果不属于该保单 → fail fast
        for r in results:
            rp = getattr(r, "policy_id", None)
            if rp != policy_id:
                raise ValueError(
                    f"policy_id mismatch: expected '{policy_id}' but got '{rp}' "
                    f"(chunk_id={getattr(r, 'chunk_id', '?')})"
                )

        # 2) 质量守卫 + 字段抽取
        cleaned = []
        for r in results:
            f = _extract_fields(r)
            if not f["text"].strip():
                continue  # 空文本 / 仅空白
            if not _is_valid_page_range(f["page_start"], f["page_end"]):
                continue  # 非法页码（<1 或 page_end < page_start）
            cleaned.append(f)

        # 3) 按 rerank_rank 排序；同分用 retrieval_rank、再 chunk_id 保持稳定
        cleaned.sort(key=lambda f: (f["rerank_rank"], f["retrieval_rank"], f["chunk_id"]))

        # 4) 去重：相同 chunk_id / 相同归一化文本
        seen_chunk_ids: set[str] = set()
        seen_norms: set[str] = set()
        deduped: List[dict] = []
        for f in cleaned:
            if f["chunk_id"] in seen_chunk_ids:
                continue
            norm = _norm_text(f["text"])
            if norm in seen_norms:
                continue
            seen_chunk_ids.add(f["chunk_id"])
            seen_norms.add(norm)
            deduped.append(f)

        # 5) overlap 裁切：对每条证据，裁掉其开头与任一先前证据结尾的重复区域
        prev_texts: List[str] = []
        for f in deduped:
            t = f["text"]
            for pt in prev_texts:
                t = _trim_leading_overlap(pt, t, self.overlap_trim_threshold)
            f["text"] = t
            prev_texts.append(t)

        # 6) 生成 Citation ID 并组装 EvidenceItem
        items: List[EvidenceItem] = []
        for idx, f in enumerate(deduped, start=1):
            items.append(
                EvidenceItem(
                    evidence_id=f"E{idx}",
                    chunk_id=f["chunk_id"],
                    policy_id=f["policy_id"],
                    source_file=f["source_file"],
                    page_start=f["page_start"],
                    page_end=f["page_end"],
                    text=f["text"],
                    retrieval_rank=f["retrieval_rank"],
                    rerank_rank=f["rerank_rank"],
                    character_count=len(f["text"]),
                    truncated=False,
                )
            )

        # 7) context budget：先到条数上限，再到字符预算
        accepted: List[EvidenceItem] = []
        total_chars = 0
        truncated_count = 0
        for item in items:
            if len(accepted) >= self.max_evidence_items:
                break
            remaining = self.max_context_characters - total_chars
            if remaining <= 0:
                break
            text = item.text
            if len(text) <= remaining:
                accepted.append(item)
                total_chars += len(text)
            else:
                truncated_text = text[:remaining]
                item.text = truncated_text
                item.character_count = len(truncated_text)
                item.truncated = True
                accepted.append(item)
                total_chars += len(truncated_text)
                truncated_count += 1
                break  # 预算耗尽

        return EvidencePack(
            policy_id=policy_id,
            query=query,
            evidence_count=len(accepted),
            evidences=accepted,
            context_character_count=total_chars,
            truncated_count=truncated_count,
        )


def build_evidence_pack(
    policy_id: str,
    query: str,
    results: Sequence[RerankedResult | RetrievalResult],
    *,
    max_evidence_items: Optional[int] = None,
    max_context_characters: Optional[int] = None,
    overlap_trim_threshold: Optional[int] = None,
) -> EvidencePack:
    """便捷函数：一行构造 EvidencePack。"""
    builder = EvidenceBuilder(
        max_evidence_items=max_evidence_items,
        max_context_characters=max_context_characters,
        overlap_trim_threshold=overlap_trim_threshold,
    )
    return builder.build(policy_id, query, results)


def render_evidence_context(pack: EvidencePack) -> str:
    """渲染可直接交给 LLM 的证据上下文（**不含任何检索评分**）。

    格式：
        [Evidence E1]
        Source: page 6
        Chunk: pingan_1810-c00009
        Text:
        ...证据文本...

    不生成答案；仅提供可追溯的证据。
    """
    if not pack.evidences:
        return ""

    blocks: List[str] = []
    for ev in pack.evidences:
        block = (
            f"[Evidence {ev.evidence_id}]\n"
            f"Source: {ev.page_label()}\n"
            f"Chunk: {ev.chunk_id}\n"
            f"Text:\n{ev.text}"
        )
        if ev.truncated:
            block += "\n[truncated due to context budget]"
        blocks.append(block)

    return "\n\n".join(blocks)
