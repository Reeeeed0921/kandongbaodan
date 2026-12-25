"""看懂保单 Backend 应用包。"""

import os
import platform
import sys

# Milvus Lite/faiss 与 BGE-M3/torch 可在同一进程内初始化多份 OpenMP
# 运行时。保留原 FastAPI 入口的 workaround，并移到包入口，使后台索引
# 与 Radar CLI 也在重依赖导入之前得到相同设置。
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# macOS arm64 上，Milvus 先连接、模型后加载时，默认线程数还会触发
# 原生层崩溃。尊重部署者显式设置的值，不改变其它平台的线程配置。
if sys.platform == "darwin" and platform.machine() == "arm64":
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")

__version__ = "0.1.0"
