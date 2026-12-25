# 文档目录

当前运行方式和目录约定以本页链接的指南及各模块 README 为准。带日期的功能说明和验收记录保留其原有范围，不能视为本次重新测试的结论。

## 使用与开发

- [按保单查看雷达](guides/按保单查看雷达.md)：每份保单独立展示关联动态与条款依据。
- [雷达本机体验](guides/雷达本机体验.md)：非会员本机搜索体验、每日额度与恢复会员门槛。
- [图片识别与本地免付款体验](guides/图片识别与本地免付款体验.md)：OCR 修复、体积实测和绕过沙箱等待的本机体验入口。
- [API 配置与连接排查](guides/API配置与连接排查.md)：配置加载、真实接口启用和连接失败排查。
- [会员与雷达额度](guides/会员与雷达额度.md)：会员支付、30 天有效期、3 份赠送分析与每天 2 次雷达搜索。
- [上传、付款与分析](guides/付款与分析流程.md)：付款确认在上传之后、分析之前，支持稍后付款和失败重试。
- [Mac 运行说明](guides/Mac运行说明.md)：首次安装、启动、检查、前端重建。
- [目录规范](architecture/目录规范.md)：各模块职责、资料放置规则和整理前后路径。
- [前端说明](../frontend/README.md)：Flutter 开发入口。
- [后端说明](../backend/README.md)：FastAPI 开发入口。
- [接口契约](api/openapi.json)：原交接包提供的 OpenAPI 快照；运行中的接口可查看 <http://127.0.0.1:8001/docs>。

## 按功能查阅

| 模块 | 文档 |
| --- | --- |
| 前端保单问答历史 | [接入记录（2026-10-28）](frontend/policy-history-20261028.md) |
| 前端雷达展示 | [衔接调整（2026-10-28）](frontend/radar-alignment-20261028.md) |
| 后端问答历史 | [接口与存储说明（2026-10-28）](backend/policy_history_api_20261028.md) |
| 应用内雷达联网发现 | [使用与实现说明（2026-11-09）](backend/radar_discovery_in_app_20261109.md) |
| 后台雷达采集 | [搜索与正文采集（2026-10-28）](backend/radar_upstream_20261028.md) |
| 雷达独立测试 | [验收指南](backend/radar_testing.md) · [合成测试资料](../backend/test_data/radar/) |
| 保单报告准确性 | [第一批整改记录（2026-10-27）](backend/summary_correctness_fixes_20261027.md) |

## 记录与归档

- [2026-11-16 联网发现与保单关联接通](maintenance/20261116-discovery-policy-link/README.md)：已有资讯回补、本地条款比对、真实未匹配状态与验证范围。
- [2026-11-16 雷达按保单展示](maintenance/20261116-radar-by-policy/README.md)：保单卡片、关联动态精简及归属隔离验证。
- [2026-11-15 测试账号不限次](maintenance/20261115-test-account-unlimited/README.md)：内置测试账号的不限次搜索与正式规则隔离。
- [2026-11-15 雷达体验验证](maintenance/20261115-radar-preview/README.md)：本机权限、每日两次及实际搜索验证。
- [2026-11-15 OCR 与分析体验修复](maintenance/20261115-ocr-preview/README.md)：本地真实识别和完整图片报告验证。
- [2026-11-14 API 连接恢复记录](maintenance/20261114-api-config/README.md)：真实接口启用与缺少配置异常处理。
- [2026-11-14 会员支付与额度记录](maintenance/20261114-membership/README.md)：会员权益、雷达限制和验证范围。
- [2026-11-14 付款与分析衔接记录](maintenance/20261114-payment-before-analysis/README.md)：业务流程与验证范围。
- [2026-11-13 目录整理记录](maintenance/20261113-reorganization/README.md)：原始文件库存与路径迁移映射。
- [当前文件完整性清单](maintenance/current_manifest.json)：本次整理后的文件基线，配合 `scripts/verify_integrity.py` 使用。
- [原交接验收记录（2026-11-09）](validation/handoff-20261109/)：保留原结果及原验收边界。
- [历史资料索引](archive/README.md)：原始交接说明、旧 README、旧前端快照和历史校验记录。

新增资料请按 [目录规范](architecture/目录规范.md) 存入对应模块，避免重新堆放在项目根目录。
