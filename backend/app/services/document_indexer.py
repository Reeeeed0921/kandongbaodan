"""将 ChunkedDocument 写入 Milvus（embed + upsert，按 policy 幂等）。

职责：
    ChunkedDocument
        → 批量 embedding（EmbeddingEngine）
        → 以「先删后插」策略写 Milvus（DocumentIndexerService）

不负责：解析 PDF、分块（由 parser / chunker 负责）、HTTP。
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from app.config import settings
from app.embeddings.embedding_engine import EmbeddingEngine
from app.embeddings.hybrid_embedding_engine import HybridEmbeddingEngine
from app.schemas.chunk import ChunkedDocument
from app.vector_store.milvus_store import HybridMilvusStore, MilvusStore


class DocumentIndexerError(Exception):
    """索引层业务异常，携带建议 HTTP 状态码。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class DocumentIndexerService:
    """保单分块索引服务。

    embedding_engine / milvus_store / parsed_dir 均可注入，便于测试使用 Fake 引擎与临时库。
    """

    def __init__(
        self,
        embedding_engine: EmbeddingEngine | None = None,
        milvus_store: MilvusStore | None = None,
        parsed_dir: Path | None = None,
        chunker_service=None,
    ) -> None:
        self.embedding_engine = embedding_engine
        self.milvus_store = milvus_store
        self.parsed_dir = (
            Path(parsed_dir) if parsed_dir is not None else settings.parsed_dir
        )
        self._chunker = chunker_service
        self._built_defaults = False

    def _ensure_defaults(self) -> None:
        if self._built_defaults:
            return
        if self.embedding_engine is None:
            from app.embeddings.embedding_engine import build_embedding_engine

            self.embedding_engine = build_embedding_engine()
        if self.milvus_store is None:
            from app.vector_store.milvus_store import MilvusStore

            self.milvus_store = MilvusStore()
        if self._chunker is None:
            from app.services.document_chunker import DocumentChunkerService

            self._chunker = DocumentChunkerService(parsed_dir=self.parsed_dir)
        self._built_defaults = True

    def index_policy(
        self, policy_id: str, chunked: ChunkedDocument | None = None
    ) -> int:
        """索引一份保单；未传入 chunked 时从 parsed_dir 读取 chunks.json。

        返回写入的 chunk 条数。
        """
        self._ensure_defaults()

        if chunked is None:
            chunked = self._chunker.load_chunked(policy_id)
            if chunked is None:
                raise DocumentIndexerError(
                    404, f"该保单尚未分块，无法索引：{policy_id}"
                )

        try:
            vectors = self.embedding_engine.embed_documents(
                [c.text for c in chunked.chunks]
            )
        except Exception as exc:
            raise DocumentIndexerError(
                500, f"文本向量化失败：{exc}"
            ) from exc

        records: List[dict] = []
        for chunk, vec in zip(chunked.chunks, vectors):
            records.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "policy_id": chunked.policy_id,
                    "source_file": chunked.source_file,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "text": chunk.text,
                    "dense_vector": vec,
                }
            )

        try:
            count = self.milvus_store.index_policy(chunked.policy_id, records)
        except Exception as exc:
            raise DocumentIndexerError(500, f"索引写入失败：{exc}") from exc

        return count


class HybridDocumentIndexerService:
    """Phase 7A 索引服务：BGE-M3 hybrid 同时产出 dense + sparse，写入 `policy_chunks_hybrid`。

    与 Phase 6 `DocumentIndexerService`（仅 dense，写 `policy_chunks`）并存，互不覆盖。
    embedding_engine / milvus_store / parsed_dir 均可注入，便于测试使用 Fake 引擎与临时库。
    """

    def __init__(
        self,
        embedding_engine: HybridEmbeddingEngine | None = None,
        milvus_store: HybridMilvusStore | None = None,
        parsed_dir: Path | None = None,
        chunker_service=None,
    ) -> None:
        self.embedding_engine = embedding_engine
        self.milvus_store = milvus_store
        self.parsed_dir = (
            Path(parsed_dir) if parsed_dir is not None else settings.parsed_dir
        )
        self._chunker = chunker_service
        self._built_defaults = False

    def _ensure_defaults(self) -> None:
        if self._built_defaults:
            return
        if self.embedding_engine is None:
            from app.embeddings.hybrid_embedding_engine import (
                build_hybrid_embedding_engine,
            )

            self.embedding_engine = build_hybrid_embedding_engine()
        if self.milvus_store is None:
            from app.vector_store.milvus_store import HybridMilvusStore

            self.milvus_store = HybridMilvusStore()
        if self._chunker is None:
            from app.services.document_chunker import DocumentChunkerService

            self._chunker = DocumentChunkerService(parsed_dir=self.parsed_dir)
        self._built_defaults = True

    def index_policy(
        self, policy_id: str, chunked: ChunkedDocument | None = None
    ) -> int:
        """索引一份保单（dense+sparse 双向量）；未传 chunked 时从 parsed_dir 读 chunks.json。

        返回写入的 chunk 条数（应等于评测集 chunk 数）。
        """
        self._ensure_defaults()

        if chunked is None:
            chunked = self._chunker.load_chunked(policy_id)
            if chunked is None:
                raise DocumentIndexerError(
                    404, f"该保单尚未分块，无法索引：{policy_id}"
                )

        try:
            embeddings = self.embedding_engine.embed_documents(
                [c.text for c in chunked.chunks]
            )
        except Exception as exc:
            raise DocumentIndexerError(
                500, f"文本向量化失败：{exc}"
            ) from exc

        if len(embeddings.sparse) != len(chunked.chunks):
            raise DocumentIndexerError(
                500,
                f"hybrid 向量条数不一致：sparse={len(embeddings.sparse)} "
                f"chunks={len(chunked.chunks)}",
            )

        records: List[dict] = []
        for chunk, dense_vec, sparse_vec in zip(
            chunked.chunks, embeddings.dense, embeddings.sparse
        ):
            records.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "policy_id": chunked.policy_id,
                    "source_file": chunked.source_file,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "text": chunk.text,
                    "dense_vector": dense_vec.tolist()
                    if hasattr(dense_vec, "tolist")
                    else list(dense_vec),
                    "sparse_vector": sparse_vec,
                }
            )

        try:
            count = self.milvus_store.index_policy(chunked.policy_id, records)
        except Exception as exc:
            raise DocumentIndexerError(500, f"索引写入失败：{exc}") from exc

        return count
