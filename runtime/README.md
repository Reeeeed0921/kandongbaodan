# Mac 离线运行资源

此目录保存运行资源，业务代码分别在 [前端](../frontend/README.md) 和 [后端](../backend/README.md)。

| 目录 / 文件 | 用途 |
| --- | --- |
| `archives/` | Apple 芯片、Intel 的 CPython 3.11 归档及原始哈希清单 |
| `wheels/common/` | 架构无关的离线 Python 依赖 |
| `wheels/arm64/`、`wheels/x86_64/` | 两种芯片对应的离线 Python 依赖 |
| `native/` | 原生动态库、来源记录与 `licenses/` 第三方许可 |
| `locks/requirements-*.lock` | 两种架构的固定依赖及哈希 |
| `模型与运行时来源.json` | 交接时记录的资源来源 |

在项目根目录双击“首次安装.command”准备环境。安装脚本位于 `scripts/mac/`，自动生成的 Python 和虚拟环境集中写入根目录 `.local/`；`native/current` 是按芯片生成的相对链接。不要将两种架构的文件混用。

业务模型保留在 `backend/models/bge-m3/` 与 `backend/paddle_cache/`，以保持后端模型路径稳定。来源 JSON 与许可按原样保留。具体步骤见 [Mac 运行说明](../docs/guides/Mac运行说明.md)。
