"""Summary retrieval, source validation, grounded generation and versioned caching."""

from __future__ import annotations

import hashlib
import json
import shutil
from threading import Lock
from weakref import WeakValueDictionary
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional

from app.config import settings
from app.llm.summary_base import SummaryGenerationError, SummaryGenerator
from app.llm.summary_deepseek import DeepSeekSummaryGenerator
from app.schemas.chunk import ChunkedDocument
from app.schemas.evidence import EvidenceItem, EvidencePack
from app.schemas.summary import SUMMARY_SCHEMA_VERSION, PolicySummaryResult, SummaryCacheEntry
from app.services.retrieval_pipeline import RetrievalPipeline, build_retrieval_pipeline
from app.services.summary_grounding import compact, is_directory_only

SUMMARY_PIPELINE_VERSION = "2026-10-27-grounded-v3"

_SUMMARY_LOCKS = WeakValueDictionary()
_SUMMARY_LOCKS_GUARD = Lock()


def _summary_lock(path: Path):
    key = str(path.resolve())
    with _SUMMARY_LOCKS_GUARD:
        lock = _SUMMARY_LOCKS.get(key)
        if lock is None:
            lock = Lock()
            _SUMMARY_LOCKS[key] = lock
        return lock

# Independent queries prevent one period from displacing the other three.
SUMMARY_TOPICS: list[tuple[str, str]] = [
    ("basic_info", "产品名称 保险公司 保险类型"),
    ("payment", "保险费 缴费期间 缴费方式 交费年期"),
    ("insurance_period", "保险期间 合同有效期"),
    ("waiting_period", "等待期 每次效力恢复 意外伤害 确诊全部条件"),
    ("grace_period", "宽限期 分期交费 首期保险费 约定支付日 次日零时 效力中止"),
    ("cooling_off_period", "犹豫期 签收合同 解除合同"),
    ("major_coverages", "保险责任 保障范围 给付保险金 豁免保险费"),
    ("exclusions", "责任免除 免责事项 不承担保险责任 其他免责 疾病定义"),
    ("roles", "投保对象 主险投保人 主险被保险人 附加险被保险人"),
    ("waived_contracts", "豁免保险费的合同 投保时约定 保险单载明 主险合同变动"),
    ("claim_timing", "保险金给付 豁免保险费 核定 达成协议 补充材料 期限"),
    ("surrender", "退保 解除合同 现金价值"),
    ("attention", "免赔额 医院限制 续保 特别约定 注意事项"),
]

_TOPIC_TERMS = {
    "basic_info": ("保险条款", "保险公司"),
    "payment": ("保险费的支付", "交费方式", "缴费期间"),
    "insurance_period": ("保险期间",),
    "waiting_period": ("等待期", "每次效力恢复", "确诊日"),
    "grace_period": ("宽限期",),
    "cooling_off_period": ("犹豫期",),
    "major_coverages": ("保险责任", "豁免保险费"),
    "exclusions": ("责任免除", "其他免责", "遗传性疾病", "先天性畸形"),
    "roles": ("投保对象", "主险投保人", "主险合同的投保人"),
    "waived_contracts": ("被豁免", "投保时约定", "主险合同的变动", "主险合同变动"),
    "claim_timing": ("达成", "核定", "补充材料"),
    "surrender": ("解除合同", "现金价值"),
    "attention": ("医院", "免赔额", "续保"),
}


class SummaryRetrievalError(SummaryGenerationError):
    """A failed check must never be presented as missing contract content."""


class SummaryCacheStore:
    def __init__(self, summaries_dir: Optional[Path] = None) -> None:
        self._dir = Path(summaries_dir) if summaries_dir is not None else settings.summaries_dir

    def path(self, policy_id: str) -> Path:
        return self._dir / f"{policy_id}.json"

    def read(self, policy_id: str) -> SummaryCacheEntry | None:
        try:
            return SummaryCacheEntry.model_validate_json(self.path(policy_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def write(
        self, policy_id: str, result: PolicySummaryResult, *,
        source_fingerprint: str = "", generation_signature: str = "",
        evidence_pool: EvidencePack | None = None, topic_hits: dict[str, list[str]] | None = None,
    ) -> SummaryCacheEntry:
        entry = SummaryCacheEntry(
            schema_version=SUMMARY_SCHEMA_VERSION,
            generated_at=datetime.now(timezone.utc).isoformat(), summary=result,
            source_fingerprint=source_fingerprint, generation_signature=generation_signature,
            evidence_pool=evidence_pool, topic_hits=topic_hits or {},
        )
        p = self.path(policy_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.is_file():
            previous = p.read_bytes()
            history = self._dir / "history" / policy_id
            history.mkdir(parents=True, exist_ok=True)
            (history / f"{hashlib.sha256(previous).hexdigest()}.json").write_bytes(previous)
        temp_path = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=p.parent, delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(entry.model_dump_json())
            temp_path.replace(p)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return entry

    def delete(self, policy_id: str) -> bool:
        p = self.path(policy_id)
        existed = p.exists()
        p.unlink(missing_ok=True)
        history = self._dir / "history" / policy_id
        if history.is_dir():
            shutil.rmtree(history)
            existed = True
        return existed


class SummaryPipeline:
    def __init__(
        self, retrieval: RetrievalPipeline, generator: Optional[SummaryGenerator] = None,
        cache: Optional[SummaryCacheStore] = None, topic_top_k: int = 3,
        parsed_dir: Path | None = None,
        require_source: bool = True,
    ) -> None:
        self._retrieval = retrieval
        self._generator = generator or DeepSeekSummaryGenerator()
        self._cache = cache or SummaryCacheStore()
        self._topic_top_k = topic_top_k
        self._parsed_dir = Path(parsed_dir) if parsed_dir is not None else settings.parsed_dir
        self._require_source = require_source
        self.last_pool: EvidencePack | None = None
        self.last_topic_hits: dict[str, list[str]] = {}

    @property
    def generator_name(self) -> str:
        return self._generator.name

    @property
    def llm_call_count(self) -> int:
        return self._generator.llm_call_count

    @property
    def structured_retry_count(self) -> int:
        return self._generator.structured_retry_count

    def _load_chunks(self, policy_id: str) -> ChunkedDocument | None:
        p = self._parsed_dir / policy_id / "chunks.json"
        if not p.exists():
            if self._require_source:
                raise SummaryRetrievalError("本项检查失败：缺少已解析的保单原文")
            return None
        try:
            document = ChunkedDocument.model_validate_json(p.read_text(encoding="utf-8"))
            if document.policy_id != policy_id or len({c.chunk_id for c in document.chunks}) != len(document.chunks):
                raise ValueError("source identity mismatch")
            return document
        except (OSError, ValueError) as exc:
            raise SummaryRetrievalError("本项检查失败：无法核对保单原文") from exc

    def _local_matches(self, document: ChunkedDocument, topic: str):
        # Literal title/keyword scan complements semantic retrieval. Adjacent
        # chunks retain continuation sentences, exclusions and nearby footnotes.
        scores = []
        for i, chunk in enumerate(document.chunks):
            if is_directory_only(chunk.text):
                continue
            text = compact(chunk.text)
            score = sum(text.count(term) for term in _TOPIC_TERMS[topic])
            if score:
                scores.append((score, i))
        selected = set()
        for _, i in sorted(scores, key=lambda x: (-x[0], x[1]))[:6]:
            for j in range(max(0, i - 1), min(len(document.chunks), i + 2)):
                if not is_directory_only(document.chunks[j].text):
                    selected.add(j)
        return [document.chunks[i] for i in sorted(selected)]

    def _build_pool(self, policy_id: str) -> EvidencePack:
        document = self._load_chunks(policy_id)
        source = {c.chunk_id: c for c in document.chunks} if document else {}
        evidences: list[EvidenceItem] = []
        by_chunk: dict[str, str] = {}
        self.last_topic_hits = {}
        self.last_pool = None

        def add(chunk, *, source_file, retrieval_rank, rerank_rank):
            if chunk.page_start < 1 or chunk.page_end < chunk.page_start:
                raise SummaryRetrievalError("本项检查失败：引用页码无法核对")
            if not chunk.text.strip() or is_directory_only(chunk.text):
                return None
            if chunk.chunk_id in by_chunk:
                return by_chunk[chunk.chunk_id]
            eid = f"E{len(evidences) + 1}"
            evidences.append(EvidenceItem(
                evidence_id=eid, chunk_id=chunk.chunk_id, policy_id=policy_id,
                source_file=source_file, page_start=chunk.page_start, page_end=chunk.page_end,
                text=chunk.text, retrieval_rank=retrieval_rank, rerank_rank=rerank_rank,
                character_count=len(chunk.text), truncated=False,
            ))
            by_chunk[chunk.chunk_id] = eid
            return eid

        for topic, query in SUMMARY_TOPICS:
            try:
                reranked = self._retrieval.retrieve_reranked(
                    policy_id, query, mode="hybrid", top_k=self._topic_top_k
                )
            except Exception as exc:
                raise SummaryRetrievalError(f"本项检查失败：{topic}检索未完成，请重试") from exc
            topic_ids = []
            for r in reranked:
                if r.policy_id != policy_id:
                    raise SummaryRetrievalError("本项检查失败：检索证据不属于当前保单")
                if document:
                    c = source.get(r.chunk_id)
                    if (c is None or document.source_file != r.source_file
                            or (c.text, c.page_start, c.page_end) != (r.text, r.page_start, r.page_end)):
                        raise SummaryRetrievalError("本项检查失败：检索索引与当前材料不一致")
                eid = add(r, source_file=r.source_file, retrieval_rank=r.retrieval_rank, rerank_rank=r.rerank_rank)
                if eid and eid not in topic_ids:
                    topic_ids.append(eid)
            if document:
                for c in self._local_matches(document, topic):
                    eid = add(c, source_file=document.source_file, retrieval_rank=0, rerank_rank=0)
                    if eid and eid not in topic_ids:
                        topic_ids.append(eid)
            self.last_topic_hits[topic] = topic_ids
        if not evidences:
            raise SummaryRetrievalError("本项检查失败：没有可核对的正文证据")
        if sum(e.character_count for e in evidences) > 100_000:
            raise SummaryRetrievalError("材料过长，本次检查未完成；需要分节核对")
        return EvidencePack(
            policy_id=policy_id, query="policy_summary", evidence_count=len(evidences),
            evidences=evidences, context_character_count=sum(e.character_count for e in evidences),
        )

    def generate(self, policy_id: str) -> PolicySummaryResult:
        pool = self._build_pool(policy_id)
        self.last_pool = pool
        return self._generator.generate(policy_id, pool)

    def _fingerprint(self, policy_id: str) -> str:
        digest = hashlib.sha256()
        for name in ("parsed.json", "chunks.json"):
            p = self._parsed_dir / policy_id / name
            digest.update(name.encode())
            try:
                digest.update(p.read_bytes() if p.exists() else b"missing")
            except OSError as exc:
                raise SummaryRetrievalError("当前材料无法读取，请重试") from exc
        return digest.hexdigest()

    def _signature(self) -> str:
        config = {
            "pipeline": SUMMARY_PIPELINE_VERSION, "topics": SUMMARY_TOPICS,
            "local_terms": _TOPIC_TERMS, "top_k": self._topic_top_k,
            "candidate_k": getattr(self._retrieval, "candidate_k", None),
            "reranker": settings.reranker_provider,
            "reranker_model": settings.reranker_model_name,
            "cloud_reranker_model": settings.siliconflow_rerank_model,
            "embedding_model": settings.embedding_model_name,
            "require_source": self._require_source,
            "generator": getattr(self._generator, "cache_signature", self._generator.name),
        }
        return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()

    def generate_or_get(self, policy_id: str) -> tuple[PolicySummaryResult, str, int, bool]:
        lock = _summary_lock(self._cache.path(policy_id))
        if not lock.acquire(timeout=2):
            raise SummaryRetrievalError("这份保单的摘要正在整理，请稍后再试")
        try:
            return self._generate_or_get_locked(policy_id)
        finally:
            lock.release()

    def _generate_or_get_locked(self, policy_id: str) -> tuple[PolicySummaryResult, str, int, bool]:
        fingerprint, signature = self._fingerprint(policy_id), self._signature()
        cached = self._cache.read(policy_id)
        if (cached is not None and cached.schema_version == SUMMARY_SCHEMA_VERSION
                and cached.summary.policy_id == policy_id
                and cached.source_fingerprint == fingerprint
                and cached.generation_signature == signature):
            return cached.summary, cached.generated_at, cached.schema_version, True
        result = self.generate(policy_id)
        if fingerprint != self._fingerprint(policy_id):
            raise SummaryRetrievalError("分析期间材料发生变化，请重试")
        entry = self._cache.write(
            policy_id, result, source_fingerprint=fingerprint, generation_signature=signature,
            evidence_pool=self.last_pool, topic_hits=self.last_topic_hits,
        )
        return result, entry.generated_at, entry.schema_version, False


def build_summary_pipeline(
    retrieval: Optional[RetrievalPipeline] = None, generator: Optional[SummaryGenerator] = None,
    cache: Optional[SummaryCacheStore] = None,
) -> SummaryPipeline:
    if retrieval is None:
        retrieval = build_retrieval_pipeline()
    return SummaryPipeline(retrieval=retrieval, generator=generator, cache=cache)
