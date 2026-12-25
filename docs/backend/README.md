# 后端文档索引

后端启动、配置、目录和测试入口见 [`../../backend/README.md`](../../backend/README.md)。这里集中存放后端功能说明和验收步骤。

| 文档 | 内容 |
| --- | --- |
| [保单历史接口](policy_history_api_20261028.md) | 个人保单历史与相关接口说明 |
| [雷达上游流程](radar_upstream_20261028.md) | 事件导入、分析、检索及解释流程 |
| [雷达测试与验收](radar_testing.md) | 隔离测试数据、命令、预期结果与验收边界 |
| [雷达应用内联网发现](radar_discovery_in_app_20261109.md) | 应用内搜索、抓取、分类和恢复行为 |
| [摘要正确性修复记录](summary_correctness_fixes_20261027.md) | 摘要相关问题、修复与回归记录 |
| [接口契约快照](../api/openapi.json) | 2026-11-09 交接包提供的 OpenAPI 快照 |

固定测试样本位于 [`../../backend/test_data/`](../../backend/test_data/README.md)，雷达离线夹具位于 `../../backend/test_data/radar/`。原始交接说明和旧版 README 保存在 [`../archive/handoff-20261109/`](../archive/handoff-20261109/backend-README.md)。实时接口以运行服务的 <http://127.0.0.1:8001/docs> 为准。

新增文档使用描述明确的文件名；专题说明放在这里，测试样本放在 `backend/test_data/`，机器生成的运行数据放在配置的 `DATA_DIR`。修改验收步骤时同步核对命令的执行目录、样本路径、环境变量及预期结果。
