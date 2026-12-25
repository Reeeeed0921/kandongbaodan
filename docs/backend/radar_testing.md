# Radar R6 独立测试与人工验收

本页面向在另一台电脑验收 Radar 的数据队友。默认路径只用临时 SQLite、合成 PDF、合成事件和离线 Fake 服务，不连接 DeepSeek、Milvus 或云端重排。`test_data/radar/` 中的 PDF、事件和标签都为合成数据，不代表真实保险事实或模型准确率。

本文命令均从项目的 `backend/` 目录执行。合成测试资料现位于 `backend/test_data/radar/`；本文仅更新目录引用，原有验收范围和费用开关保持原意。

## 1. 准备独立环境

在 `backend/` 根目录安装 `requirements.txt`，并为这次测试创建**全新**数据目录。下列环境变量应在同一个终端中保留到全部步骤结束。不要改动已有 `.env` 中的 DeepSeek Key。

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export APP_ENV=development
export DATA_DIR="$(mktemp -d /tmp/radar-r6.XXXXXX)"
export UPLOADS_DIR="$DATA_DIR/uploads"
export PARSED_DIR="$DATA_DIR/parsed"
export VECTOR_STORE_DIR="$DATA_DIR/vector_store"
export RADAR_ENABLE_REAL_LLM_SMOKE=0
export RADAR_ENABLE_REAL_RETRIEVAL_SMOKE=0
export RADAR_ENABLE_CLOUD_RETRIEVAL_SMOKE=0
export RADAR_DB="$DATA_DIR/radar_mock.sqlite3"
```

受控 CLI 要求显式指定 `--db`、一个用户 ID 和有限数量的事件。Mock 数据库必须位于上述独立 `DATA_DIR` 中，且不能是 `DATA_DIR/auth.sqlite3`。`scripts/radar_test_setup.py` 只接受尚无用户和保单的 Mock 数据库，拒绝覆盖现有测试夹具。

## 2. 导入 events.json，准备并解析测试保单

先用 R1 导入脚本导入两条合成事件，再建立一次性测试用户和保单。辅助脚本将仓库内的合成 PDF 复制进独立目录，调用项目现有 PDF 解析与分块服务，生成带真实 PDF 页码的 `parsed.json` 和 `chunks.json`。它仅为 **Fake Retrieval** 标记测试保单 `ready`；此步骤**没有**生成 Milvus 索引。

```bash
python scripts/radar_import.py test_data/radar/events.json --db "$RADAR_DB" --allow-test-data
python scripts/radar_test_setup.py --db "$RADAR_DB"
```

记录第二条命令输出的 `user_id`，在终端设置 `RADAR_USER_ID`。脚本不会在终端输出 Bearer token；一次性 token 写在权限为 `0600` 的 `$DATA_DIR/radar_test_token.txt`，测试后删除整个临时目录。

```bash
export RADAR_USER_ID="填入上一步输出的 user_id"
```

合成 PDF 是 [synthetic_critical_illness_policy.pdf](../../backend/test_data/radar/synthetic_critical_illness_policy.pdf)，合成事件是 [events.json](../../backend/test_data/radar/events.json)。PDF 有两页且带可解析文本，供后续可选的真实 PDF → Embedding → Milvus Smoke Test 使用。此处的离线扫描只使用解析后的本地 chunks。

## 3. 执行一次受控扫描

先预览，再显式执行。`scan` 默认 dry-run，只有 `--execute` 才写入扫描记录和匹配结果。`--fake-llm` 与 `--fake-retrieval` 只能用于隔离 Mock 环境；`--max-events` 上限为 20，默认只取 1 条。

```bash
python scripts/radar_scan.py scan --db "$RADAR_DB" --test-environment --user-id "$RADAR_USER_ID" --latest --max-events 2 --fake-llm --fake-retrieval
python scripts/radar_scan.py scan --db "$RADAR_DB" --test-environment --user-id "$RADAR_USER_ID" --latest --max-events 2 --fake-llm --fake-retrieval --execute
```

第二条命令应返回 `status=completed`、`scanned_event_count=2`、`scanned_policy_count=1`、`matched_count=1`、`not_matched_count=1`、`llm_request_count=0`、`token_usage_status=unavailable`。这里的“匹配”仅为合成夹具的流程断言。重复执行一次，当前的 R2 分析、R3 结果和 R4 解释应被复用；如事件输入、归属或合同状态变化，旧结果应失效。

可以用 `--event-id ID` 多次指定有限批量；`list-events` 可查内部 ID：

```bash
python scripts/radar_scan.py list-events --db "$RADAR_DB" --test-environment
```

如需在外部调度器中定期运行，请固定单个 `--user-id`、有限的 `--max-events`、显式 `--db` 和完整环境变量。R6 不提供遍历全部用户的默认任务，也没有公众扫描接口。

## 4. 调用四个 Radar API

四个接口为 `GET /api/v1/radar/overview`、`GET /api/v1/radar/feed`、`GET /api/v1/radar/events/{event_id}`、`PATCH /api/v1/radar/events/{event_id}/user-state`，均需 Bearer 登录。生产 API 使用 `DATA_DIR/auth.sqlite3`，并且**故意不展示 Mock 事件**；上面的隔离 Mock 数据库不会被普通 API 读取。请用默认集成测试验证四接口的正向响应：

```bash
pytest -q tests/test_radar_scan.py::test_published_related_event_flows_through_all_four_http_endpoints
```

该测试在临时数据库中构造已处理、由测试审核人发布的正式夹具，通过 FastAPI TestClient 真实调用四个路由，并检查保单归属、证据映射与用户状态。它不发布仓库内的 Mock 事件。若在另一台电脑上做人工联调，应另行导入真实且可公开的事件，在人工核查来源后发布，并使用正常上传/索引得到的 `ready` 保单。此时以该环境的登录 token 和事件 ID 调用：

```bash
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/radar/overview
curl -H "Authorization: Bearer $TOKEN" 'http://127.0.0.1:8000/api/v1/radar/feed?tab=mine&limit=10'
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/v1/radar/events/$EVENT_ID"
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"is_read":true}' "http://127.0.0.1:8000/api/v1/radar/events/$EVENT_ID/user-state"
```

`industry` 可用 `tab=industry`，列表游标取上一页的 `next_cursor`。Mock 事件请求详情返回 404、不会进入 `mine` 或 `industry`，也不能更新用户状态，这是发布边界的预期行为。四接口的个性化响应使用 `Cache-Control: no-store`。

## 5. 正式事件的受控审核和发布

本节**仅用于具备真实来源与人工核查条件的正式事件**。从事件原文中抽取的投诉仍是单方主张，来源 URL 存在也不等于核验通过。先用 `scripts/radar_import.py` 导入 `is_test_data=false` 的正式 `events.json`；新事件默认不可发布。R2 结构化须单独准备，真实 DeepSeek 调用受下节独立开关限制。人工逐个核查来源后，记录来源状态并双重确认可发布内容：

```bash
python scripts/radar_scan.py prepare-event --db "$FORMAL_DB" --event-id "$EVENT_ID" --allow-real-llm --max-llm-requests 1 --execute
python scripts/radar_scan.py review-source --db "$FORMAL_DB" --event-id "$EVENT_ID" --source-id "$SOURCE_ID" --verification-status source_verified --reviewed-by "$REVIEWER" --confirm-source-checked --execute
python scripts/radar_scan.py publish --db "$FORMAL_DB" --event-id "$EVENT_ID" --reviewed-by "$REVIEWER" --confirm-source-reviewed --confirm-content-publishable --execute
```

示例中的真实 R2 命令只有在 `RADAR_ENABLE_REAL_LLM_SMOKE=1`、命令行预算和有效 DeepSeek Key 均显式设置时才允许执行；没有这些条件时应停在人工准备阶段。`publish` 要求所有来源已人工标明核验状态、当前 R2 分析有效，并留存审核人；不把投诉升级为“已证实违规”。如需撤回：`python scripts/radar_scan.py withdraw --db "$FORMAL_DB" --event-id "$EVENT_ID" --reviewed-by "$REVIEWER" --execute`。这些是后台操作，不开放公众 HTTP 接口。

数据层也执行相同的来源审核门槛：旧数据库中若有过去标成 `published`、但没有逐条来源审核记录的事件，升级后会暂时从公开 Feed 消失；记录不会被删除。逐条核查并用 `review-source` 补录审核后，符合当前 R2 和发布条件的事件才重新可见。

## 6. 导出结果，与 gold_labels.csv 比较

导出当前用户仍有效的匹配及 R3 合同证据；输出路径必须尚不存在，文件权限为 `0600`。导出可能包含私人合同摘录，按私有资料保管。

```bash
python scripts/radar_scan.py export --db "$RADAR_DB" --test-environment --user-id "$RADAR_USER_ID" --max-events 2 --output "$DATA_DIR/radar_results.json"
```

用 `radar_events.external_id` 将导出的内部 `event_id` 映射到 [gold_labels.csv](../../backend/test_data/radar/gold_labels.csv)。逐行检查：`related` 是否判成 `matched`，`unrelated` 是否被拒绝，以及 `evidences[]` 的 `chunk_id`、`page_start/page_end`、摘录是否对应 PDF。把误匹配、漏匹配、页码/原文错误记入 [review_template.csv](../../backend/test_data/radar/review_template.csv)，并附上复核说明。不要把这两行合成标签换算成真实场景的准确率。

## 7. 可选的真实检索 Smoke Test 与费用门槛

真实检索必须在另一份隔离数据目录中，通过现有保单上传/解析/分块/Embedding/索引流程创建 `ready` 保单；第 2 节的 Fake `ready` 标记不能替代 Milvus 索引。先确认本地 Milvus、BGE-M3 和重排配置可用，再对单个用户、单个事件执行，检查返回证据是否来自该保单的真实 PDF 页码。真实 RetrievalPipeline 需要 `RADAR_ENABLE_REAL_RETRIEVAL_SMOKE=1` 与 `--allow-real-retrieval` 同时开启，即使仅使用本地模型也是如此。

真实 DeepSeek：先确认环境中的 `DEEPSEEK_MODEL` 是服务商当前支持的模型（例如 `deepseek-flash`；旧 `deepseek-chat` 已停用），设置 `RADAR_ENABLE_REAL_LLM_SMOKE=1`，并在命令中同时提供 `--allow-real-llm --max-llm-requests 1`；单次命令最多处理 2 个事件，预算最多 10 次请求。云端重排还需 `RADAR_ENABLE_CLOUD_RETRIEVAL_SMOKE=1` 和 `--allow-cloud-retrieval`，并先开启真实检索门槛。这些开关默认关闭。Token 用量仅记录服务商实际返回的数据；缺失时为 `unavailable`，不推测。没有脱敏正式事件和真实可用索引时，不应声称真实 Milvus 或模型效果已通过。

在确实准备好已审核事件、真实索引和调用预算后，可用下面的单事件命令做人工 Smoke。若该环境使用云端重排，还须额外启用上一段的云端开关和参数。命令中的 ID 均须来自该隔离环境，不要使用合成样本 ID。

请求预算是上限；若用户名下多份保单产生多个 `matched`，每份尚未解释的匹配可能各需一次 R4 请求。预算不足时结果保留 R3 证据并标记解释 `pending`，需要后续受控重扫补齐。

```bash
export RADAR_ENABLE_REAL_RETRIEVAL_SMOKE=1
export RADAR_ENABLE_REAL_LLM_SMOKE=1
python scripts/radar_scan.py scan --db "$FORMAL_DB" --user-id "$USER_ID" --event-id "$EVENT_ID" --max-events 1 --allow-real-retrieval --allow-real-llm --max-llm-requests 2 --execute
```

## 8. 扫描状态与恢复

`never_scanned` 表示从未有扫描记录；`running` 表示执行中；`completed` 仅表示本轮计划中的事件 × ready 保单均完成匹配处理；`partial_failed` 表示成功与失败并存；`failed` 表示本轮未完成有效任务。仅 `completed` 更新 `last_scanned_at`。`matched` 需要 R3 合同证据；`not_matched` 表示有依据拒绝；`insufficient_evidence` 表示不能判断。未提供解释生成器或请求预算耗尽时，R3 证据仍可查看，R4 明确标为 `pending`；它不是已生成的 AI 解释。R4 调用失败保留证据并记录 `fallback` 和部分失败。修复临时问题后重跑同一受控命令，已有当前版本结果会复用，失败工作项可安全重试。
