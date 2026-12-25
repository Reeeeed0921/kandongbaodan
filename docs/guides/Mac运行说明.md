# Mac 运行说明

本说明对应 2026-11-13 整理后的目录。项目业务内容来自 2026-11-09 交接包；原始说明与验收边界见 [交接版本说明](../archive/handoff-20261109/版本与测试说明.md)。

## 首次安装和启动

1. 保持整个项目文件夹完整，建议预留至少 12 GB 空间。支持 macOS 12 及以上的 Apple 芯片和 Intel Mac。
2. 双击项目根目录的 [首次安装.command](../../首次安装.command)，等待包内 Python 与对应芯片的离线依赖准备完成。
3. 双击 [检查运行环境.command](../../检查运行环境.command)。它会检查本机依赖和模型文件，并联网检查 DeepSeek 模型及余额。
4. 双击 [启动看懂保单.command](../../启动看懂保单.command)。浏览器会打开 <http://127.0.0.1:8080/>；首次选择“测试账号一键登录”。后端地址是 <http://127.0.0.1:8001/>。
5. 保持启动终端运行；结束使用时按 `Ctrl+C` 停止本启动器创建的服务。

仅运行现有网页无需 Flutter。包内 Python 与依赖的安装无需 Homebrew、Xcode 或管理员权限。摘要、问答及雷达联网发现仍需要网络和可用的团队 API 账户。

如需核验本机真实 OCR、Embedding 和向量检索，运行 [检查真实模型.command](../../检查真实模型.command)。该检查也会联网检查 API 模型和余额，应以本机实际输出判断结果。

## 文件和数据位置

| 内容 | 当前路径 |
| --- | --- |
| 后端配置 | `backend/.env` |
| 本机业务数据 | `backend/data/`，运行后生成 |
| 前端源码 / 现有网页 | `frontend/lib/` / `frontend/build/web/` |
| BGE-M3 模型 | `backend/models/bge-m3/` |
| OCR 模型缓存 | `backend/paddle_cache/` |
| Python 安装包 | `runtime/archives/` |
| 离线依赖 / 版本锁文件 | `runtime/wheels/` / `runtime/locks/` |
| 原生运行库 | `runtime/native/` |
| 安装后 Python 基座 | `.local/python/<芯片>/python/` |
| 当前 Python 环境 | `.local/current/`，由安装脚本维护 |

后端配置中保留了交接包的团队凭据，维护时不要将真实密钥写入前端或文档。首次运行没有个人保单是原交接包的预期状态，可上传自己的测试材料。

## 修改前端后重建网页

另外安装兼容的 Flutter SDK；`frontend/pubspec.yaml` 要求 Dart `>=3.12.0 <4.0.0`。从项目根目录执行：

```bash
cd frontend
flutter pub get
flutter build web --release --dart-define=KDBD_API_BASE_URL=http://127.0.0.1:8001 --dart-define=AUTH_MOCK_ENABLED=true
```

构建会更新 `frontend/build/web/`，再次启动项目即可使用新网页。这里的测试账号开关对应本地交接环境；正式登录及部署配置应在部署时单独安排。前后端开发细节见 [前端说明](../../frontend/README.md) 和 [后端说明](../../backend/README.md)。

## 常见情况

- **双击脚本没有执行**：在终端输入 `bash `，将对应 `.command` 文件拖入终端后回车，保留系统提示及报错。
- **8001 或 8080 端口被占用**：先退出自己此前启动的服务，再重试；启动器会提示占用情况。
- **移动整个项目后出现环境路径问题**：重新运行“首次安装.command”，安装脚本会按新位置准备对应环境。
- **网页能打开但分析失败**：查看后端终端输出，并依次运行环境检查和真实模型检查；网页或健康接口可用并不能证明模型分析已可用。

## 核验整理后的文件

安装后，从项目根目录执行：

```bash
.local/current/bin/python3 scripts/verify_integrity.py
```

该脚本使用 `docs/maintenance/current_manifest.json` 检查本次整理后的文件基线。后续改过源码或重建网页时，清单差异需要结合自己的修改核对。原始交接清单已单独保存在 `docs/archive/handoff-20261109/`，其中路径保留交接时的样子。

原交接记录注明，当时未完成 Mac 实机的安装、OCR 和检索验收。原记录中的测试数字属于相应日期和版本；本次目录整理不会替代真实模型或完整业务流程验收。
