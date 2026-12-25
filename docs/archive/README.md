# 历史资料

本目录保存原交接文件及开发过程中的历史快照，供追溯来源和比较改动。当前启动方式见 [Mac 运行说明](../guides/Mac运行说明.md)，当前目录见 [目录规范](../architecture/目录规范.md)。

## 原交接资料：2026-11-09

[handoff-20261109/](handoff-20261109/) 保留了原始说明、旧模块 README、原完整性清单及 Mac 交接检查结果：

- [先读我_队友交接说明.md](handoff-20261109/先读我_队友交接说明.md) 与 [Mac运行说明.md](handoff-20261109/Mac运行说明.md) 是原包中的两份相同文档，均按原样保留。
- [版本与测试说明.md](handoff-20261109/版本与测试说明.md) 记录交接版本的功能和验证边界。
- [frontend-README.md](handoff-20261109/frontend-README.md) 与 [backend-README.md](handoff-20261109/backend-README.md) 是原模块说明，部分阶段描述早于最终交接版本，当前开发请使用各模块的新 README。
- [交接完整性清单.json](handoff-20261109/交接完整性清单.json) 保留原路径、大小和 SHA256；整理后的路径已记录在 [迁移映射](../maintenance/20261113-reorganization/migration_map.json)。
- [Mac交接检查结果.json](handoff-20261109/Mac交接检查结果.json) 与 [原 audit_results.json](../validation/handoff-20261109/audit_results.json) 在原包中内容相同，分别保留其来源位置。

原 [验收记录](../validation/handoff-20261109/) 单独归入 `docs/validation/`，其中的结果仍属于原记录的环境与版本。

## 前端历史过程资料

[frontend/](frontend/) 包含颜色与玻璃效果调整前的源码快照、旧测试 JSONL、保留 UI 的哈希和雷达交接哈希。`before/` 下的 Dart 文件属于历史快照，实际前端代码位于项目根目录的 `frontend/lib/`。

历史哈希记录中可能引用当时工作目录内、未随本交接包提供的文件。保留原内容用于追溯，不把它当作当前项目的完整性清单。

## 维护约定

历史原件保留日期和原结论；后续纠正、补充或迁移说明另写新文档并链接到这里。原始路径不随当前目录重写。原记录中的“未测试”“未部署”或测试通过数，均应结合其记录日期理解。
