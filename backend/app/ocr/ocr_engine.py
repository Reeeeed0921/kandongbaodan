"""OCR 引擎实现。

职责边界（严格遵守）：
    - 输入：单页图像（PNG bytes）
    - 输出：该页识别后的原始文本（多行合并为一个字符串）

不负责：
    policy_id / 文件存储 / API / parsed.json 写盘 / 业务状态流转

当前实现 PaddleOcrEngine 对接 PaddleOCR（中文通用场景）。
paddleocr 在本模块内惰性导入——只有真正构建引擎时才 import，
因此未安装 paddleocr 时本模块被 import 不会报错，应用启动不受影响。
"""

from __future__ import annotations

import io
import os
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


class OcrUnavailableError(Exception):
    """OCR 引擎不可用：依赖未安装或初始化失败。"""


class OcrEngine(ABC):
    """OCR 引擎抽象接口。

    子类只需实现 recognize：把一张图像识别成文本。
    后续若要换成其他引擎（只要仍是本地、非 LLM），实现本接口即可，
    解析服务编排逻辑无需改动。
    """

    @abstractmethod
    def recognize(self, image_bytes: bytes) -> str:
        """识别单页图像，返回识别到的原始文本（多行用换行分隔）。

        识别失败应抛出异常，由编排层决定是降级还是报错。
        """


class PaddleOcrEngine(OcrEngine):
    """基于 PaddleOCR 的中文通用 OCR 引擎。

    paddleocr 在构造时才惰性导入，避免拖累不需要 OCR 的部署。
    初始化参数关闭了与「扫描件兜底」无关的预处理（版面方向分类、
    图像矫正、文本行方向分类），既提速也避免无谓的依赖与模型下载。
    """

    def __init__(self, **model_kwargs: Any) -> None:
        # Set this before importing PaddleX; its import can perform source checks.
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        cache = Path(os.environ.get("PADDLE_PDX_CACHE_HOME") or
                     Path(__file__).resolve().parents[2] / "paddle_cache")
        # PaddleOCR 3.7 changed its defaults to v6. This offline package ships v5.
        # Explicit existing directories prevent implicit model selection/downloads.
        model_kwargs.setdefault("ocr_version", "PP-OCRv5")
        for role, name in (("detection", "PP-OCRv5_server_det"),
                           ("recognition", "PP-OCRv5_server_rec")):
            model_kwargs.setdefault(f"text_{role}_model_name", name)
            directory = Path(model_kwargs.get(f"text_{role}_model_dir") or
                             cache / "official_models" / model_kwargs[f"text_{role}_model_name"])
            if not all((directory / filename).is_file() and (directory / filename).stat().st_size > 0
                       for filename in ("inference.json", "inference.pdiparams", "inference.yml")):
                raise OcrUnavailableError("包内本地 OCR 模型缺失或不完整，请检查 paddle_cache")
            model_kwargs[f"text_{role}_model_dir"] = str(directory.resolve())
        model_kwargs.setdefault("device", "cpu")
        # Bound detector work on full-resolution scans; boxes are mapped back
        # to the original image for recognition. CPU threading is kept modest
        # to avoid OpenMP contention on the supported Mac runtime.
        model_kwargs.setdefault("cpu_threads", 1)
        model_kwargs.setdefault("text_det_limit_type", "max")
        model_kwargs.setdefault("text_det_limit_side_len", 960)
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise OcrUnavailableError(
                "未安装 paddleocr，无法启用 OCR 兜底。请安装：pip install paddleocr"
            ) from exc

        # The packaged PP-OCRv5 model also fails with the current Linux
        # oneDNN backend; use the compatible CPU implementation by default.
        model_kwargs.setdefault("enable_mkldnn", False)

        try:
            self._ocr = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                **model_kwargs,
            )
        except Exception as exc:  # 模型下载失败 / 平台不兼容等
            raise OcrUnavailableError(f"PaddleOCR 初始化失败：{exc}") from exc

    def recognize(self, image_bytes: bytes) -> str:
        """识别 PNG 字节。

        PaddleOCR 3.x 的 predict/ocr 只接受文件路径(str)或 numpy 数组，
        不接受原始 PNG 字节，因此这里先把字节转成 RGB numpy 数组再推理。
        返回结构同时兼容 2.x（嵌套列表）与 3.x（OCRResult 对象）。
        """
        try:
            image = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
            # predict() can be lazy; inference errors must also be wrapped while
            # consuming its results, rather than escaping after this try block.
            return _extract_text(self._ocr.predict(image))
        except Exception as exc:
            raise OcrUnavailableError(f"OCR 识别失败：{exc}") from exc


def _extract_text(result: Any) -> str:
    """从 PaddleOCR 输出中提取纯文本（按行拼接）。

    兼容三种结构：
      - 3.x OCRResult 对象（或 dict）：带 ``rec_texts`` 字段，值为字符串列表
      - 3.x 个别变体：dict 中直接出现字符串列表字段
      - 2.x：[[ [bbox, ("文本", score)], ... ], ...]
    """
    if not result:
        return ""

    lines: list[str] = []
    for page in result:
        # PaddleOCR 3.x：OCRResult 对象（或 dict）暴露 rec_texts 列表
        rec_texts = getattr(page, "rec_texts", None)
        if rec_texts is None and isinstance(page, dict):
            rec_texts = page.get("rec_texts")
        if isinstance(rec_texts, (list, tuple)) and rec_texts:
            lines.extend(str(t) for t in rec_texts)
            continue

        # 3.x 个别变体：直接遍历字段收集字符串列表
        if isinstance(page, dict):
            for value in page.values():
                if (
                    isinstance(value, (list, tuple))
                    and value
                    and isinstance(value[0], str)
                ):
                    lines.extend(str(t) for t in value)
            continue

        # 2.x：每行是 [bbox, ("文本", score)]
        if isinstance(page, (list, tuple)):
            for item in page:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    continue
                text = item[1]
                if isinstance(text, (list, tuple)) and text:
                    lines.append(str(text[0]))
                elif isinstance(text, str):
                    lines.append(text)

    return "\n".join(line for line in lines if line and line.strip())


# 引擎较重（首次会加载模型），按 (enabled, kind) 缓存单例，
# 避免每条解析请求都重新构造、重复加载模型。
_ENGINE_CACHE: dict[tuple[bool, str], OcrEngine | None] = {}


def build_ocr_engine(
    enabled: bool = True,
    kind: str = "paddle",
) -> OcrEngine | None:
    """构建 OCR 引擎；不可用或关闭时返回 None（表示回退原生文本层）。

    返回 None 是合法状态，解析服务据此跳过 OCR，不影响解析主流程。
    同一 (enabled, kind) 仅构造一次并缓存，供后续请求复用。
    """
    key = (enabled, kind)
    if key in _ENGINE_CACHE:
        return _ENGINE_CACHE[key]

    engine: OcrEngine | None = None
    if enabled and kind == "paddle":
        try:
            engine = PaddleOcrEngine()
        except OcrUnavailableError:
            logging.getLogger(__name__).warning("本地 OCR 引擎未能初始化，扫描页将保持未识别状态")
            # Do not permanently cache a failed initialization as a ready engine.
            return None

    _ENGINE_CACHE[key] = engine
    return engine
