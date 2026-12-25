"""Read-only retrieval hints from source-validated cached summary citations.

Only original chunk text is used. Generated fact values/explanations are never
fed back as evidence. Missing/stale cache simply leaves normal retrieval active.
"""
from pathlib import Path
import hashlib
from app.config import settings
from app.schemas.chunk import ChunkedDocument
from app.schemas.summary import SummaryCacheEntry
from app.schemas.retrieval import RerankedResult


def cached_topic_hints(policy_id: str) -> dict[str,list[RerankedResult]]:
    try:
        entry=SummaryCacheEntry.model_validate_json((Path(settings.summaries_dir)/f'{policy_id}.json').read_text(encoding='utf-8'))
        if entry.summary.policy_id!=policy_id:return {}
        folder=Path(settings.parsed_dir)/policy_id
        parsed=(folder/'parsed.json').read_bytes();chunk_bytes=(folder/'chunks.json').read_bytes()
        fingerprint=hashlib.sha256()
        for name,data in [('parsed.json',parsed),('chunks.json',chunk_bytes)]:
            fingerprint.update(name.encode());fingerprint.update(data)
        if entry.source_fingerprint!=fingerprint.hexdigest():return {}
        document=ChunkedDocument.model_validate_json(chunk_bytes)
        if document.policy_id!=policy_id:return {}
        chunks={c.chunk_id:c for c in document.chunks}
        output={}
        for topic,fact in [('payment',entry.summary.payment.premium),('period',entry.summary.coverage_periods.insurance_period)]:
            hits=[]
            for citation in fact.citations:
                chunk=chunks.get(citation.chunk_id)
                if chunk is None or (chunk.page_start,chunk.page_end)!=(citation.page_start,citation.page_end):continue
                compact=lambda t:''.join(t.split())
                if not citation.excerpt.strip() or compact(citation.excerpt) not in compact(chunk.text):continue
                hits.append(RerankedResult(policy_id=policy_id,chunk_id=chunk.chunk_id,text=chunk.text,
                    page_start=chunk.page_start,page_end=chunk.page_end,source_file=document.source_file,
                    retrieval_score=0,retrieval_rank=0,reranker_score=0,rerank_rank=0))
            if hits:output[topic]=hits[:2]
        return output
    except (OSError,ValueError):
        return {}
