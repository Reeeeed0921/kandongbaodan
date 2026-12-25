"""文档分块服务。

职责：
    读取 data/parsed/<policy_id>/parsed.json（**只读，绝不修改**）
        → 调用 app/chunking/chunker 做确定性分块
        → 写入 data/parsed/<policy_id>/chunks.json

chunks.json 与 parsed.json 放在同一个 policy 目录下，
沿用现有 parsed_dir 存储结构，不另起目录。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.chunking.chunker import chunk_document
from app.config import settings
from app.schemas.chunk import ChunkedDocument
from app.schemas.document import ParsedDocument
from app.services.document_parser import PARSED_FILENAME

CHUNKED_FILENAME = "chunks.json"


class DocumentChunkError(Exception):
    """分块层业务异常，携带建议的 HTTP 状态码与错误说明。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class DocumentChunkerService:
    """保单文档分块服务。

    parsed_dir / chunk_size / chunk_overlap 均可注入，便于测试使用临时目录与小参数。
    """

    def __init__(
        self,
        parsed_dir: Path | None = None,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
    ) -> None:
        self.parsed_dir = (
            Path(parsed_dir) if parsed_dir is not None else settings.parsed_dir
        )
        self.chunk_size = (
            chunk_size if chunk_size is not None else settings.chunk_size
        )
        self.chunk_overlap = (
            chunk_overlap if chunk_overlap is not None else settings.chunk_overlap
        )

    def parsed_path(self, policy_id: str) -> Path:
        """解析结果 JSON 路径（不保证存在）。"""
        return self.parsed_dir / policy_id / PARSED_FILENAME

    def chunks_path(self, policy_id: str) -> Path:
        """分块结果 JSON 路径（不保证存在）。"""
        return self.parsed_dir / policy_id / CHUNKED_FILENAME

    def load_parsed(self, policy_id: str) -> ParsedDocument:
        """读取 parsed.json；不存在时抛 404。"""
        path = self.parsed_path(policy_id)
        if not path.is_file():
            raise DocumentChunkError(404, f"该保单尚未解析，无法分块：{policy_id}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DocumentChunkError(500, f"解析结果读取失败：{exc}") from exc
        return ParsedDocument(**data)

    def chunk_policy(self, policy_id: str) -> ChunkedDocument:
        """对已解析的保单执行分块，并持久化 chunks.json。

        parsed.json 全程只读；分块结果写入同目录的 chunks.json。
        """
        document = self.load_parsed(policy_id)

        try:
            chunked = chunk_document(
                document, chunk_size=self.chunk_size, chunk_overlap=self.chunk_overlap
            )
        except ValueError as exc:
            raise DocumentChunkError(400, str(exc)) from exc

        self._write_chunked(policy_id, chunked)
        return chunked

    def load_chunked(self, policy_id: str) -> ChunkedDocument | None:
        """读取已保存的分块结果，不存在返回 None。"""
        path = self.chunks_path(policy_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DocumentChunkError(500, f"分块结果读取失败：{exc}") from exc
        return ChunkedDocument(**data)

    def _write_chunked(self, policy_id: str, chunked: ChunkedDocument) -> None:
        """写入 chunks.json（先写临时文件再原子替换）。"""
        target_dir = self.parsed_dir / policy_id
        target_dir.mkdir(parents=True, exist_ok=True)

        target = target_dir / CHUNKED_FILENAME
        tmp = target.with_name(f"{CHUNKED_FILENAME}.tmp")

        payload = json.dumps(chunked.model_dump(), ensure_ascii=False, indent=2)
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(target)
