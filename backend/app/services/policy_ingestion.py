"""Phase 10A — 保单 ingestion 编排服务。

职责：把「上传后的 PDF」推进到「可问答」状态：

    uploaded
      → processing (stage: parse → chunk → index)
      → ready | failed

设计取舍（MVP 单机，不引入 Celery/Kafka）：
- 状态落盘为 <parsed_dir>/<policy_id>/status.json，进程重启后仍可读取。
- 失败时**不假装 ready**：记录 failed + error + stage，且绝不删除/改写原始 PDF。
- 可重试：failed 或历史遗留的 processing 都可再次调用 ingest() 重跑，
  ingest() 内部是幂等的（重新 parse/chunk/index）。
- 本阶段不自动后台巡检；恢复手段是「重新 ingest」或后续加启动扫描。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from app.config import settings
from app.schemas.document import ParsedDocument

# 生命周期状态
STATUS_UPLOADED = "uploaded"
STATUS_PROCESSING = "processing"
STATUS_READY = "ready"
STATUS_FAILED = "failed"

# 处理阶段（与 status=processing 同时使用）
STAGE_PARSE = "parse"
STAGE_CHUNK = "chunk"
STAGE_INDEX = "index"
STAGE_READY = "ready"


class PolicyIngestionError(RuntimeError):
    """ingestion 失败（受控错误，带 stage 便于定位）。"""

    def __init__(self, stage: str, detail: str) -> None:
        self.stage = stage
        self.detail = detail
        super().__init__(f"[{stage}] {detail}")


def _status_path(policy_id: str) -> Path:
    """状态文件路径（落在 parsed 目录内，随 policy 数据一起备份/删除）。"""
    return Path(settings.parsed_dir) / policy_id / "status.json"


def read_status(policy_id: str) -> dict:
    """读取状态；不存在时按「已上传未处理」返回。"""
    p = _status_path(policy_id)
    if not p.exists():
        return {
            "policy_id": policy_id,
            "status": STATUS_UPLOADED,
            "stage": None,
            "error": None,
            "updated_at": None,
        }
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        # 状态文件损坏：保守视为 uploaded（可重新 ingest），不伪装 ready
        return {
            "policy_id": policy_id,
            "status": STATUS_UPLOADED,
            "stage": None,
            "error": "status file unreadable",
            "updated_at": None,
        }


def write_status(
    policy_id: str,
    status: str,
    stage: Optional[str] = None,
    error: Optional[str] = None,
) -> dict:
    """写入状态（落盘持久化）。"""
    payload = {
        "policy_id": policy_id,
        "status": status,
        "stage": stage,
        "error": error,
        "updated_at": time.time(),
    }
    p = _status_path(policy_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


class PolicyIngestionService:
    """上传 → parse → chunk → index → ready 的编排。"""

    def __init__(self, parser=None, chunker=None, indexer=None) -> None:
        # 依赖可注入（测试用轻量 fake）；默认走与 API 相同的构造方式
        self._parser = parser
        self._chunker = chunker
        self._indexer = indexer

    # 惰性构造真实依赖（避免 import 即加载模型）
    def _services(self):
        if self._parser is None:
            from app.api.policies import get_parser_service

            self._parser = get_parser_service()
        if self._chunker is None:
            from app.api.policies import get_chunker_service

            self._chunker = get_chunker_service()
        if self._indexer is None:
            from app.api.policies import get_indexer

            self._indexer = get_indexer()
        return self._parser, self._chunker, self._indexer

    def ingest(self, policy_id: str) -> dict:
        """执行完整 ingestion；成功写 ready，失败写 failed（不破坏原始 PDF）。"""
        stage = STAGE_PARSE
        write_status(policy_id, STATUS_PROCESSING, stage)
        try:
            parser, chunker, indexer = self._services()
            document = parser.parse_policy(policy_id)
            if isinstance(document, ParsedDocument) and (
                document.needs_ocr or not document.pages
                or any((not page.has_text or not page.text.strip()) and not page.is_blank for page in document.pages)
            ):
                raise PolicyIngestionError(STAGE_PARSE, 'source_pages_incomplete')
            stage = STAGE_CHUNK
            write_status(policy_id, STATUS_PROCESSING, stage)
            chunker.chunk_policy(policy_id)
            stage = STAGE_INDEX
            write_status(policy_id, STATUS_PROCESSING, stage)
            indexer.index_policy(policy_id)
        except Exception as exc:
            # 失败：保留 failed + 出错阶段；原始 PDF 与已有产物均不删除
            write_status(
                policy_id, STATUS_FAILED, getattr(exc, "stage", None) or stage, str(exc)
            )
            return read_status(policy_id)
        return write_status(policy_id, STATUS_READY, STAGE_READY)

    def is_ready(self, policy_id: str) -> bool:
        return read_status(policy_id).get("status") == STATUS_READY
