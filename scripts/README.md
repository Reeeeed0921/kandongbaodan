# 项目级工具

| 入口 | 作用 |
| --- | --- |
| `mac/bootstrap_mac.sh` | 自动识别 Mac 芯片、准备包内 Python 和离线依赖，执行安装 / 检查 / 启动 |
| `mac/mac_runtime.py` | 环境检查、可选真实模型检查，以及前后端进程管理 |
| `mac/start_local.py` | 调用 Mac 启动入口的 Python 包装 |
| `mac/check_environment.py` | 调用 Mac 环境检查入口的 Python 包装 |
| `verify_integrity.py` | 检查整理后的文件清单，或在确认变更后更新该清单 |

普通使用直接运行根目录四个 `.command` 文件。后端业务脚本继续保留在 `backend/scripts/`，前端开发辅助工具保留在 `frontend/tool/`。

从项目根目录检查当前交付文件：

```bash
python3 scripts/verify_integrity.py
```

确认后续修改并需要建立新的文件基线时：

```bash
python3 scripts/verify_integrity.py --refresh
```

该操作仅更新 `docs/maintenance/current_manifest.json`，不覆盖原始交接清单，也不代表完成业务测试。生成环境、缓存和业务数据不计入交付校验，已随包提供的 `frontend/build/web/` 计入。
