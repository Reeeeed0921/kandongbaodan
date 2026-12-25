# 雷达上游：DeepSeek 搜索与正文采集

## 实现范围

公开保险事件搜索 → Fetch 正文 → 持久化候选箱 → 保险相关性判断及六类分类 → Radar 事件导入 → 现有 R2 分析 → 待审核。

Search、Fetch 按 [DeepSeek 官方协议](https://api-docs.deepseek.com/guides/search/) 接入。Search 返回 `results`；Fetch 返回含 `title`、`content` 的 JSON，content 为 Markdown。搜索摘要不代替正文；搜索排名、authority 分数不被当成事实核验。

这是一项可执行的后台采集任务，不是公众 HTTP 接口。没有修改前端，不会在启动后端或刷新雷达时自动扣费运行，也没有安装定时任务。没有调用真实 API，没有新增或运行测试；接口兼容性和实际采集效果仍需配置后联调。

## 环境变量

从系统环境变量或项目根目录 `.env` 读取，系统环境优先：

| 变量 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY` | 分类、R2 分析；默认也用于 Search / Fetch |
| `DEEPSEEK_SEARCH_API_KEY` | 可选，单独覆盖 Search 凭据 |
| `DEEPSEEK_FETCH_API_KEY` | 可选，单独覆盖 Fetch 凭据 |
| `DEEPSEEK_SEARCH_ENDPOINT` | 默认 `https://api.deepseek.com/v1/tools/search` |
| `DEEPSEEK_FETCH_ENDPOINT` | 默认 `https://api.deepseek.com/v1/tools/fetch` |
| `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | 沿用项目模型配置 |
| `RADAR_UPSTREAM_TIMEOUT_S` | 单次读取超时，默认 30 秒 |
| `RADAR_UPSTREAM_MAX_CONTENT_CHARS` | 正文长度上限，默认 40000 字符；超限留待处理，不静默截断 |

未填写的独立 key 会回退到通用 key。分类和分析仍需要通用 key。示例配置中不放真实密钥。上游采集使用独立的 `--execute` 和预算参数，R6 的 `RADAR_ENABLE_*_SMOKE` 开关仍只作用于已有扫描命令。

## 运行

在后端目录执行。以下 `data/auth.sqlite3` 仅适用于默认 DATA_DIR；自定义部署必须将 `--db` 指向实际 `DATA_DIR/auth.sqlite3`。如指向另一数据库，采集结果不会出现在应用使用的数据库中。

先查看计划（不联网、不写数据库、不要求密钥）：

```bash
python scripts/radar_collect.py --db data/auth.sqlite3
```

执行六类事件搜索，默认最近 7 天，每类最多 5 条，单次处理最多 10 篇：

```bash
python scripts/radar_collect.py --db data/auth.sqlite3 --execute
```

默认最多 6 次 Search、10 次 Fetch、20 次模型请求。分类通常消耗一次模型请求，R2 分析通常再消耗一次；失败也计入本地请求预算。默认不在单次运行内重试，避免隐式追加费用。API 鉴权或余额错误停止相应批次；超时、限流和其他失败记录后可稍后续跑。

小批量运行：

```bash
python scripts/radar_collect.py --db data/auth.sqlite3 --category regulation --count 2 --max-articles 2 --max-llm-requests 4 --execute
```

其他分类：`claim_dispute`、`company_notice`、`court_case`、`consumer_complaint`、`media_report`。搜索分类只是找线索，最终事件类别由正文分类决定，仍需人工复核。

也可传 `--query '保险 理赔 判决 after:2026-10-01'`，最多六条，每条最多 128 字符。自定义查询需自行带日期条件；不应放入私人保单全文、姓名、身份证号或其他私人信息。本实现不会读取用户保单来构造查询。

只处理数据库里尚未完成的候选，不重复搜索：

```bash
python scripts/radar_collect.py --db data/auth.sqlite3 --resume --execute
```

`--skip-analysis` 仍做分类和导入，但暂不做 R2 分析；以后省略该参数续跑即可补上。每批最多 50 篇、每条搜索最多 20 个结果、最多 100 次模型请求。相同数据库用文件锁拒绝采集任务并发，进程退出会释放锁。

退出码：0 表示本批无报告错误；1 表示有失败、待补信息或预算用尽；2 表示配置、锁或存储初始化问题。空搜索结果是正常结果，不伪造事件补充列表。

## 保存与恢复

- `radar_discovery_inbox` 保存来源 URL、搜索返回的标题/站点/日期、查询词、首次发现时间、抓取正文、分类证据、事件 ID 和错误码。
- 去重以规范化 URL 的 SHA-256 为键，保留查询参数，移除 fragment；同一 URL 不因出现在不同分类里重复导入。不同 URL 报道同一事件尚未做语义合并。
- 已成功抓取的正文和已通过校验的分类可在续跑时复用。成功导入的事件不会重写。采集与入库之间进程中断，可通过确定性的 external_id 找回已写入事件。
- 同 URL 的后续文章修订不会自动覆盖已导入事件，避免改动已审核记录；需要沿用人工修订流程。
- 未提供时区明确的发布日期、日期明显在未来、正文缺失/过短/超长，均留下错误码等待补充，不用抓取时间冒充发表时间。缺失日期的候选再次被搜索命中时可以补充元数据，再续跑；也可人工核实后通过已有 JSON 导入流程录入。
- 候选错误码包括 `publication_date_needs_review`、`content_length_out_of_range`、`classification_ungrounded`、`analysis_pending`、`search_http_429` 等。正文是网页数据，不作为系统指令执行。
- 不自动提权来源核验状态、不把投诉写成确认事实、不公开测试事件；正式采集拒绝写入已有 Mock 事件的数据库。

## 接到现有雷达

新事件仍为 `pending_review`、来源 `unverified`。管理员通过既有 `scripts/radar_scan.py list-events` 找到事件，核查日期、分类、来源与内容，再使用 `review-source` 和 `publish`。详细参数见 [已有审核发布文档](radar_testing.md#5-正式事件的受控审核和发布)。

发布后，行业动态可读取；“与我相关”还需要现有 R6 针对用户的保单匹配扫描。此任务不自动发布、不扫描所有用户，也不添加调度器。后续可以由部署侧定时调用这条有界命令；每次调度的费用上限、审核积压和来源质量需要单独管理。
