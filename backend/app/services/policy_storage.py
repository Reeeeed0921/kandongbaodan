"""保单文件存储服务。

职责（只做文件系统相关的事情）：
    - 创建 policy 目录
    - 流式保存上传的 PDF（带体积上限，不一次性读入内存）
    - 查询 policy 是否存在

不负责：请求参数校验、HTTP 响应构造（这些属于 API 层）。

磁盘结构：
    <base_dir>/<policy_id>/original.pdf
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path, PurePosixPath

from fastapi import UploadFile
import pymupdf
from PIL import Image

from app.config import settings
from app.parsers.pdf_parser import PDF_MAGIC
from app.services.pdf_limits import check_pdf_pages, check_page_count, PdfPageLimitError
from app.services.disk_monitor import require_disk_space

# 磁盘上统一使用的文件名，避免中文名、特殊字符、路径穿越等问题
ORIGINAL_FILENAME = "original.pdf"
METADATA_FILENAME = "metadata.json"

# 流式读取时的分块大小
_CHUNK_SIZE = 1024 * 1024  # 1 MB


class PolicyStorageError(Exception):
    """存储层业务异常，携带建议的 HTTP 状态码与错误说明。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class PolicyStorage:
    """保单文件存储。

    base_dir / max_bytes 可注入，便于测试时使用临时目录与小上限。
    """

    def __init__(
        self,
        base_dir: Path | None = None,
        max_bytes: int | None = None,
    ) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else settings.uploads_dir
        self.max_bytes = max_bytes if max_bytes is not None else settings.max_upload_bytes

    def policy_dir(self, policy_id: str) -> Path:
        """返回 policy 专属目录（不保证存在）。"""
        return self.base_dir / policy_id

    def exists(self, policy_id: str) -> bool:
        """判断该 policy 的原始 PDF 是否已落盘。"""
        return (self.policy_dir(policy_id) / ORIGINAL_FILENAME).is_file()

    async def save(self, policy_id: str, upload: UploadFile) -> int:
        """流式保存上传文件，返回写入的字节数。

        校验顺序：
            1. 首块必须以 %PDF- 开头（真实文件头，不依赖扩展名与 Content-Type）
            2. 总体积不超过 max_bytes
            3. 文件不能为空

        任一校验失败都会抛出 PolicyStorageError，并清理已写入的半截目录。
        """
        require_disk_space(self.base_dir, reserve_bytes=self.max_bytes * 2)
        target_dir = self.policy_dir(policy_id)
        target_dir.mkdir(parents=True, exist_ok=True)

        written = 0
        try:
            with (target_dir / ORIGINAL_FILENAME).open("wb") as out:
                while True:
                    chunk = await upload.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    if written == 0 and not chunk.startswith(PDF_MAGIC):
                        raise PolicyStorageError(
                            400, "文件不是有效的 PDF（文件头不是 %PDF-）"
                        )
                    written += len(chunk)
                    if written > self.max_bytes:
                        raise PolicyStorageError(
                            413,
                            f"文件过大，单个文件不能超过 "
                            f"{self.max_bytes // (1024 * 1024)} MB",
                        )
                    require_disk_space(target_dir, reserve_bytes=len(chunk))
                    out.write(chunk)
        except PolicyStorageError:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise
        except Exception:
            # 写入失败时不要留下残缺目录
            shutil.rmtree(target_dir, ignore_errors=True)
            raise

        if written == 0:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise PolicyStorageError(400, "文件为空，请上传有效的 PDF")

        try:
            check_pdf_pages(target_dir / ORIGINAL_FILENAME, allow_unreadable=True)
        except PdfPageLimitError as exc:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise PolicyStorageError(413, str(exc)) from exc
        return written

    def read_bytes(self, policy_id: str) -> bytes:
        """读取已保存的原始 PDF（供后续解析阶段使用）。"""
        return (self.policy_dir(policy_id) / ORIGINAL_FILENAME).read_bytes()

    def save_metadata(self, policy_id: str, filenames: list[str],
                      insured_person: dict | None = None) -> None:
        """Record display names without changing the historical original.pdf layout."""
        target = self.policy_dir(policy_id) / METADATA_FILENAME
        payload = {
            "original_filename": filenames[0],
            "original_filenames": filenames,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "insured_person": insured_person,
            "analysis_payment_required": True,
        }
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        pending.replace(target)

    def read_insured_person(self, policy_id: str) -> dict | None:
        try:
            metadata = json.loads((self.policy_dir(policy_id) / METADATA_FILENAME).read_text(encoding="utf-8"))
            value = metadata.get("insured_person") if isinstance(metadata, dict) else None
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def update_insured_person(self, policy_id: str, person: dict) -> None:
        target = self.policy_dir(policy_id) / METADATA_FILENAME
        try:
            metadata = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                metadata = {}
        except (OSError, ValueError):
            metadata = {}
        metadata["insured_person"] = person
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        pending.replace(target)

    def list_policies(self) -> list[dict]:
        """List stored PDFs, including records created before metadata existed."""
        if not self.base_dir.is_dir():
            return []
        items = []
        for policy_dir in self.base_dir.iterdir():
            original = policy_dir / ORIGINAL_FILENAME
            if not policy_dir.is_dir() or not original.is_file():
                continue
            metadata = {}
            try:
                metadata = json.loads(
                    (policy_dir / METADATA_FILENAME).read_text(encoding="utf-8")
                )
                if not isinstance(metadata, dict):
                    metadata = {}
            except (OSError, ValueError):
                pass
            name = metadata.get("original_filename")
            uploaded_at = metadata.get("uploaded_at")
            items.append({
                "policy_id": policy_dir.name,
                "insured_person": metadata.get("insured_person"),
                "original_filename": name if isinstance(name, str) and name else ORIGINAL_FILENAME,
                "uploaded_at": (
                    uploaded_at if isinstance(uploaded_at, str) and uploaded_at
                    else datetime.fromtimestamp(original.stat().st_mtime, timezone.utc).isoformat()
                ),
            })
        items.sort(key=lambda item: item["uploaded_at"], reverse=True)
        return items

    async def save_batch(self, policy_id: str, uploads: list[UploadFile]) -> int:
        """Validate and merge ordered PDF/image attachments into one original.pdf.

        Both the aggregate input and the merged output obey max_bytes. No partial
        policy is left behind when validation or conversion fails.
        """
        require_disk_space(self.base_dir, reserve_bytes=self.max_bytes * 2)
        target_dir = self.policy_dir(policy_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        total_input = 0
        sources: list[Path] = []
        try:
            for index, upload in enumerate(uploads):
                suffix = PurePosixPath(upload.filename or "").suffix.lower()
                source = target_dir / f"attachment_{index}{suffix}"
                written = 0
                with source.open("wb") as handle:
                    while True:
                        chunk = await upload.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        if written == 0 and not _valid_magic(suffix, chunk):
                            raise PolicyStorageError(400, f"第 {index + 1} 个附件的文件内容与格式不符")
                        written += len(chunk)
                        total_input += len(chunk)
                        if total_input > self.max_bytes:
                            raise PolicyStorageError(413, "附件总大小超过上传上限")
                        require_disk_space(target_dir, reserve_bytes=len(chunk))
                        handle.write(chunk)
                if written == 0:
                    raise PolicyStorageError(400, f"第 {index + 1} 个附件为空")
                sources.append(source)

            total_pages = 0
            with pymupdf.open() as merged:
                for index, source in enumerate(sources):
                    try:
                        # PyMuPDF merges PDFs and image pages, but it does not
                        # decode WebP directly. Normalize WebP to PNG first.
                        document_input = (
                            pymupdf.open(stream=_webp_as_png(source), filetype="png")
                            if source.suffix.lower() == ".webp"
                            else pymupdf.open(stream=source.read_bytes(), filetype=source.suffix.lstrip("."))
                        )
                        with document_input as document:
                            if document.page_count < 1 or document.is_encrypted:
                                raise ValueError("附件无可用页面或已加密")
                            total_pages += document.page_count
                            check_page_count(total_pages)
                            if document.is_pdf:
                                merged.insert_pdf(document)
                            else:
                                with pymupdf.open(
                                    stream=document.convert_to_pdf(), filetype="pdf"
                                ) as image_pdf:
                                    merged.insert_pdf(image_pdf)
                    except PdfPageLimitError as exc:
                        raise PolicyStorageError(413, str(exc)) from exc
                    except Exception as exc:
                        raise PolicyStorageError(400, f"第 {index + 1} 个附件无法解析") from exc

                output = target_dir / "merged.tmp"
                merged.save(output)
            size = output.stat().st_size
            if size > self.max_bytes:
                raise PolicyStorageError(413, "合并后的 PDF 超过上传上限")
            output.replace(target_dir / ORIGINAL_FILENAME)
            for source in sources:
                source.unlink()
            return size
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise


def _valid_magic(suffix: str, first_chunk: bytes) -> bool:
    if suffix == ".pdf":
        return first_chunk.startswith(PDF_MAGIC)
    if suffix == ".png":
        return first_chunk.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return first_chunk.startswith(b"\xff\xd8\xff")
    if suffix == ".webp":
        return first_chunk.startswith(b"RIFF") and first_chunk[8:12] == b"WEBP"
    return False


def _webp_as_png(source: Path) -> bytes:
    """Decode WebP safely, then hand PNG bytes to PyMuPDF for PDF merging."""
    with Image.open(source) as image:
        if image.format != "WEBP" or image.width * image.height > 50_000_000:
            raise ValueError("WebP 图像无效或尺寸过大")
        rgba = image.convert("RGBA")
        white = Image.new("RGB", rgba.size, "white")
        white.paste(rgba, mask=rgba.getchannel("A"))
        output = BytesIO()
        white.save(output, format="PNG")
        return output.getvalue()
