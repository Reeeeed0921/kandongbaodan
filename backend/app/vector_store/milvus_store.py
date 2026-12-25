"""Milvus 向量库封装（本地开发用 Milvus Lite，单文件数据库）。

职责边界（严格遵守）：
    - 连接 / 建表（collection）
    - insert / upsert / delete
    - similarity search（带 policy_id 过滤）
    - 元数据字段落库与回填

不负责生成 embedding（由 EmbeddingEngine 负责）。

设计要点：
    - URI 来自配置，未来从本地文件迁移到 Standalone（http://localhost:19530）
      时只需改配置，业务代码不需重写。
    - 索引同一份保单采用「先 delete 同 policy_id 实体，再 insert」的幂等策略，
      避免重复写入 53×N 份。
    - 所有查询强制 policy_id 过滤，保障多保单数据隔离（产品级基础）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

from app.config import settings

# 回填/输出字段（search 结果统一返回这些元数据）
_OUTPUT_FIELDS = [
    "chunk_id",
    "policy_id",
    "source_file",
    "page_start",
    "page_end",
    "text",
]


class MilvusStore:
    """对 pymilvus.MilvusClient 的薄封装。"""

    def __init__(
        self,
        uri: str | None = None,
        collection_name: str | None = None,
        dimension: int | None = None,
        metric_type: str | None = None,
    ) -> None:
        self.uri = uri or settings.milvus_uri
        self.collection_name = collection_name or settings.milvus_collection_name
        self.dimension = dimension or settings.embedding_dimension
        self.metric_type = (metric_type or settings.milvus_metric_type).upper()
        self._client = None

    # ------------------------------------------------------------------ #
    # 连接 / 建表
    # ------------------------------------------------------------------ #
    @property
    def client(self):
        if self._client is None:
            from pymilvus import MilvusClient

            Path(self.uri).parent.mkdir(parents=True, exist_ok=True)
            self._client = MilvusClient(
                uri=self.uri,
                timeout=20,
                grpc_options={
                    "grpc.keepalive_time_ms": 120000,
                    "grpc.keepalive_permit_without_calls": False,
                },
            )
            self.ensure_collection()
        return self._client

    def ensure_collection(self) -> None:
        """幂等建表：已存在则跳过。"""
        from pymilvus import (
            CollectionSchema,
            DataType,
            FieldSchema,
        )

        if self.client.has_collection(self.collection_name):
            return

        fields = [
            FieldSchema(
                name="chunk_id",
                dtype=DataType.VARCHAR,
                is_primary=True,
                max_length=128,
            ),
            FieldSchema(name="policy_id", dtype=DataType.VARCHAR, max_length=128),
            FieldSchema(name="source_file", dtype=DataType.VARCHAR, max_length=512),
            FieldSchema(name="page_start", dtype=DataType.INT64),
            FieldSchema(name="page_end", dtype=DataType.INT64),
            FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(
                name="dense_vector",
                dtype=DataType.FLOAT_VECTOR,
                dim=self.dimension,
            ),
        ]
        schema = CollectionSchema(fields, enable_dynamic_field=False)
        self.client.create_collection(
            collection_name=self.collection_name, schema=schema
        )

        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name="dense_vector",
            metric_type=self.metric_type,
            index_type="AUTOINDEX",
        )
        self.client.create_index(
            collection_name=self.collection_name, index_params=index_params
        )
        self._ensure_loaded()

    def _ensure_loaded(self) -> None:
        """Milvus Lite 中新建的 collection（以及从磁盘载入的已存在 collection）
        必须先 load 才能 search；否则报 'Collection ... is in state released'。
        已加载时重复 load 可能抛错，故整体静默忽略。
        """
        try:
            self.client.load_collection(self.collection_name)
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # 写操作
    # ------------------------------------------------------------------ #
    def index_policy(self, policy_id: str, records: List[dict]) -> int:
        """幂等索引：先删除该保单旧实体，再插入当前 chunks。返回插入条数。"""
        self.delete_policy(policy_id)
        if records:
            self.client.insert(
                collection_name=self.collection_name, data=records
            )
        self._flush()
        return len(records)

    def delete_policy(self, policy_id: str) -> None:
        """删除某保单的全部实体。"""
        if self.client.has_collection(self.collection_name):
            self.client.delete(
                collection_name=self.collection_name,
                filter=f'policy_id == "{policy_id}"',
            )
            self._flush()

    def _flush(self) -> None:
        """确认写入可持久化；失败交给上层标记 failed。"""
        self.client.flush(self.collection_name)

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def search(
        self,
        policy_id: str,
        query_vector: List[float],
        top_k: int | None = None,
    ) -> List[dict]:
        """在指定保单范围内做向量相似度检索（COSINE）。

        返回 list[dict]，按相似度降序，每条含：
        chunk_id / policy_id / source_file / page_start / page_end / text / score
        """
        top_k = top_k or settings.retrieval_default_top_k
        self._ensure_loaded()
        results = self.client.search(
            collection_name=self.collection_name,
            data=[query_vector],
            limit=top_k,
            filter=f'policy_id == "{policy_id}"',
            output_fields=[
                "chunk_id",
                "policy_id",
                "source_file",
                "page_start",
                "page_end",
                "text",
            ],
        )
        return self._format_hits(results)

    def _format_hits(self, results) -> List[dict]:
        """将 pymilvus 返回的 List[List[dict]]（取第 0 个查询）格式化为统一 dict 列表。

        兼容 pymilvus 3.x 主键在 hit["chunk_id"]、INT64 字段以字符串回写等情况。
        """
        hits = results[0] if results else []
        out: List[dict] = []
        for hit in hits:
            entity = hit.get("entity", {}) or {}
            # pymilvus 3.x 把主键放在 hit["chunk_id"]（旧版为 hit["id"]）；entity 也回带一份。
            chunk_id = hit.get("chunk_id") or hit.get("id") or entity.get("chunk_id")
            # Milvus Lite 回写的 INT64 字段可能是字符串，显式转 int 以保证 schema 类型。
            try:
                page_start = int(entity.get("page_start", 0))
            except (TypeError, ValueError):
                page_start = 0
            try:
                page_end = int(entity.get("page_end", 0))
            except (TypeError, ValueError):
                page_end = 0
            out.append(
                {
                    "chunk_id": chunk_id,
                    "policy_id": entity.get("policy_id"),
                    "source_file": entity.get("source_file", ""),
                    "page_start": page_start,
                    "page_end": page_end,
                    "text": entity.get("text", ""),
                    "score": hit.get("distance"),
                }
            )
        return out

    def dense_search(
        self,
        policy_id: str,
        dense_vec: List[float],
        top_k: int | None = None,
        output_fields: List[str] | None = None,
    ) -> List[dict]:
        """Dense 向量检索（anns_field=dense_vector, COSINE）。单向量集合的默认检索同 search()。"""
        top_k = top_k or settings.retrieval_default_top_k
        self._ensure_loaded()
        results = self.client.search(
            collection_name=self.collection_name,
            data=[dense_vec],
            anns_field="dense_vector",
            limit=top_k,
            filter=f'policy_id == "{policy_id}"',
            output_fields=output_fields or _OUTPUT_FIELDS,
        )
        return self._format_hits(results)

    def count_entities(self, policy_id: str | None = None) -> int:
        """统计实体数；可指定 policy_id 过滤。"""
        expr = None if policy_id is None else f'policy_id == "{policy_id}"'
        try:
            self._ensure_loaded()
            res = self.client.query(
                self.collection_name, filter=expr, output_fields=["chunk_id"]
            )
            return len(res)
        except Exception:
            # Collection-wide row_count cannot answer a policy-filtered query.
            if policy_id is not None:
                raise
            try:
                stats = self.client.get_collection_stats(self.collection_name)
                return int(stats.get("row_count", 0))
            except Exception:
                return 0

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


class HybridMilvusStore(MilvusStore):
    """双向量集合（dense FLOAT_VECTOR + sparse SPARSE_FLOAT_VECTOR）。

    collection 名称默认 `policy_chunks_hybrid`，与 Phase 6 的 `policy_chunks` 并存可比较。
    支持：
        dense_search  (anns_field=dense_vector,  COSINE)
        sparse_search (anns_field=sparse_vector, IP)
        hybrid_search (dense + sparse 两路 AnnSearchRequest + RRFRanker 融合)
    所有检索强制 policy_id 过滤（数据隔离），且幂等 reindex。
    """

    def __init__(
        self,
        uri: str | None = None,
        collection_name: str | None = None,
        dimension: int | None = None,
        metric_type: str | None = None,
        sparse_metric_type: str = "IP",
        rrf_k: int = 60,
    ) -> None:
        # 默认使用独立的 hybrid DB / collection（非 Phase 6 的 dense 库），
        # 保证 API / pipeline / indexer 三处调用点无需各自传 URI 也能一致。
        uri = uri or settings.milvus_hybrid_uri
        collection_name = collection_name or settings.milvus_hybrid_collection_name
        super().__init__(uri, collection_name, dimension, metric_type)
        self.sparse_metric_type = sparse_metric_type.upper()
        self.rrf_k = rrf_k

    # ------------------------------------------------------------------ #
    # 建表（hybrid schema）
    # ------------------------------------------------------------------ #
    def ensure_collection(self) -> None:
        from pymilvus import (
            CollectionSchema,
            DataType,
            FieldSchema,
        )

        if self.client.has_collection(self.collection_name):
            return

        fields = [
            FieldSchema(
                name="chunk_id",
                dtype=DataType.VARCHAR,
                is_primary=True,
                max_length=128,
            ),
            FieldSchema(name="policy_id", dtype=DataType.VARCHAR, max_length=128),
            FieldSchema(name="source_file", dtype=DataType.VARCHAR, max_length=512),
            FieldSchema(name="page_start", dtype=DataType.INT64),
            FieldSchema(name="page_end", dtype=DataType.INT64),
            FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(
                name="dense_vector",
                dtype=DataType.FLOAT_VECTOR,
                dim=self.dimension,
            ),
            FieldSchema(
                name="sparse_vector",
                dtype=DataType.SPARSE_FLOAT_VECTOR,
            ),
        ]
        schema = CollectionSchema(fields, enable_dynamic_field=False)
        self.client.create_collection(
            collection_name=self.collection_name, schema=schema
        )

        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name="dense_vector",
            index_type="AUTOINDEX",
            metric_type=self.metric_type,
        )
        index_params.add_index(
            field_name="sparse_vector",
            index_type="SPARSE_INVERTED_INDEX",
            metric_type=self.sparse_metric_type,
        )
        self.client.create_index(
            collection_name=self.collection_name, index_params=index_params
        )
        self._ensure_loaded()

    # ------------------------------------------------------------------ #
    # 写操作（hybrid records 含 dense_vector + sparse_vector）
    # ------------------------------------------------------------------ #
    def index_policy(self, policy_id: str, records: List[dict]) -> int:
        """幂等索引：先删除该保单旧实体，再插入当前 chunks（dense+sparse）。"""
        self.delete_policy(policy_id)
        if records:
            self._ensure_loaded()
            self.client.insert(collection_name=self.collection_name, data=records)
            self._flush()
        return len(records)

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def sparse_search(
        self,
        policy_id: str,
        sparse_vec: Dict[int, float],
        top_k: int | None = None,
        output_fields: List[str] | None = None,
    ) -> List[dict]:
        """Sparse 向量检索（anns_field=sparse_vector, IP）。

        度量类型在 ensure_collection 建索引时已固定为 sparse_metric_type（IP），
        search 时无需再传 param（MilvusClient.search 不接受该关键字，会触发多重传参错误）。
        """
        top_k = top_k or settings.retrieval_default_top_k
        self._ensure_loaded()
        results = self.client.search(
            collection_name=self.collection_name,
            data=[sparse_vec],
            anns_field="sparse_vector",
            limit=top_k,
            filter=f'policy_id == "{policy_id}"',
            output_fields=output_fields or _OUTPUT_FIELDS,
        )
        return self._format_hits(results)

    def hybrid_search(
        self,
        policy_id: str,
        dense_vec: List[float],
        sparse_vec: Dict[int, float],
        top_k: int | None = None,
        sparse_top_k: int | None = None,
        output_fields: List[str] | None = None,
    ) -> List[dict]:
        """两路检索 + RRF 融合。

        - dense 与 sparse 各先用较大的 candidate 窗口（sparse_top_k）召回，
          再由 RRFRanker 按排名融合，最终返回 top_k。
        - 不把 dense 分数与 sparse 分数直接相加（二者量纲不同），符合 Phase 7A 设计。
        """
        from pymilvus import AnnSearchRequest, RRFRanker

        top_k = top_k or settings.retrieval_default_top_k
        sparse_top_k = sparse_top_k or max(top_k * 2, 10)
        self._ensure_loaded()
        expr = f'policy_id == "{policy_id}"'
        req_dense = AnnSearchRequest(
            data=[dense_vec],
            anns_field="dense_vector",
            param={"metric_type": self.metric_type},
            limit=sparse_top_k,
            filter=expr,
        )
        req_sparse = AnnSearchRequest(
            data=[sparse_vec],
            anns_field="sparse_vector",
            param={"metric_type": self.sparse_metric_type},
            limit=sparse_top_k,
            filter=expr,
        )
        ranker = RRFRanker(k=self.rrf_k)
        results = self.client.hybrid_search(
            collection_name=self.collection_name,
            reqs=[req_dense, req_sparse],
            ranker=ranker,
            limit=top_k,
            output_fields=output_fields or _OUTPUT_FIELDS,
        )
        return self._format_hits(results)
