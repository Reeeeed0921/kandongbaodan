# Phase 9.8 — Policy Summary / 保单体检 报告

## A. Summary Schema

- `SummaryFactStatus`: found / not_found / unclear / not_applicable
- `SummaryFact`: `{status, value, explanation, citation_ids, citations}` —— 统一单值事实结构；
  **not_found 时 value 必须 null（禁止脑补）**，found 时 value 非空 + ≥1 citation。
- `InsuranceType`: critical_illness / medical / life / annuity / accident / other / unclear
- `AttentionType`: payment / coverage_limit / waiting_period / exclusion / surrender / renewal / claim_condition / other
- 分节：`basic_info(product_name/insurer/insurance_type)`、`payment(premium/payment_period/payment_frequency)`、
  `coverage_periods(insurance/waiting/grace/cooling_off)`、`major_coverages[]`、`major_exclusions[]`、
  `surrender(rule/cash_value/cooling_off_effect)`、`attention_items[]`。
- `SUMMARY_SCHEMA_VERSION = 1`（缓存不兼容时重新生成）。

## B. API contract

- `GET /api/v1/policies/{policy_id}/summary`：不存在→404、未 ready→409、ready→200（复用 `_require_ready_policy`）。
- 生成失败→502（受控，不暴露内部细节/Key）。
- 响应 `PolicySummaryResponse`：Flutter 只需渲染 section/title/value/conditions/citation/status，无需任何保险逻辑。

## C. Multi-topic retrieval 设计

7 个主题分别 `retrieve_reranked`（不改变底层 RetrievalPipeline）：
basic_info / payment / coverage_period / major_coverages / exclusions / surrender / attention。
每主题 top_k=3，避免单 query「总结这份保单」漏掉缴费/免责/退保/等待期。

## D. Evidence 构建

各主题结果汇总 + chunk_id 去重 → 统一 EvidencePool（E1..En，每主题记录命中 evidence id）。
复用 `EvidenceItem` 结构，citation 的 page/chunk/text 全部由后端映射，模型只给 E 编号。

## E. Generation strategy

**单 call**（一次 DeepSeek 结构化 JSON 输出），理由：
- claim verification 已证明单 call 处理复杂 JSON 可靠（18/18 零失败）；
- 成本/延迟最低（一次调用）；
- 用 `response_format=json_object` + 强 schema 校验 + 1 次 retry 兜底。
代价：单 call 延迟 38–100s（输出 JSON 长），靠缓存吸收。备选：拆 section 可降单次 schema 复杂度，但总延迟更高。

## F. Caching strategy

`data/summaries/{policy_id}.json`（`SummaryCacheEntry` 含 `schema_version` + `generated_at`）。
首次生成→写缓存；之后直接返回；schema 不兼容→重新生成。`DELETE /policies/{id}` 同时删除 summary。

## G. Unit tests

`tests/test_policy_summary.py`：24 passed（全 fake/mock，无真实 API）。
覆盖：validate_fact（found/not_found 禁 value/unclear/not_applicable）、citation 映射（合法/E99/重复/格式错误）、
generator 解析（合法/脑补拒绝/malformed/非法保险类型/无 citation 条目）、pipeline（multi-topic 检索 7 次 + 去重 + metadata）、
cache（首次生成/复用/schema mismatch 重生成/删除）、API（200/404/409/502）。

## H. Full pytest

**246 passed / 10 skipped / 0 failed / 0 xfailed**（回归前）。

## I. 6-policy 真实回归 metrics（真实 DeepSeek + SiliconFlow）

| 指标 | 值 |
|---|---|
| Fact Status Accuracy | 0.9200 |
| Fact Value Accuracy | 0.8696（3 处为标点/数字假阴性，见 K）|
| Citation Validity（结构无效数）| 0 |
| **Hallucinated Fact Count** | **0** ✅ |
| Missing Fact Count | 1 |
| False Found Count | 0 |
| Core Coverage Recall | **1.0** ✅ |
| Core Exclusion Recall | 0.1667（gold 设计过严，见 K）|

## J. 每份保单 latency / token

| case | total latency | DeepSeek latency | prompt tok | completion tok |
|---|---|---|---|---|
| cpic | 46.4s | 38.4s | 8655 | 4170 |
| chinalife_zhengbao | 108.0s | 100.0s | 5640 | 11768 |
| chinalife_kangning | 105.7s | 97.8s | 7977 | 10742 |
| nci | 107.5s | 100.0s | 5717 | 9675 |
| taikang | 69.5s | 61.9s | 8977 | 7774 |
| pingan | 99.3s | 91.2s | 6357 | 10539 |

平均 ~89s/份，~7170 prompt + ~9111 completion tokens/份。

## K. 失败案例（不隐藏）

1. **core_exclusion_recall = 0.1667（最需关注）**：模型实际**高质量提取了免责条款**（6 份均有具体、准确的免责，
   如「故意杀害」「故意犯罪」「吸毒酒驾」「遗传疾病」「既往症」「高风险运动」等，且带 citation），
   但 title 用的是**具体免责条款**而非章节标题「责任免除」——gold 要求 title 含「责任免除」字样才命中。
   **这是 gold 设计过严，非模型失败**。实际免责提取质量高。
2. **taikang insurer = not_found（1 个 missing）**：泰康 PDF 内公司全名可能表述不同，模型未找到精确全名。
3. **3 处 fact_value 假阴性**：括号全半角（chinalife_zhengbao/pingan 产品名）+ 中文数字（taikang 保险期间「一年」vs「1年」）。
   内容实际正确，是 value_match 对标点/数字归一化敏感所致。

## L. 是否建议 Freeze V1 Policy Summary API

**建议可 Freeze（条件性）**：
- 安全核心达标：**Hallucinated Fact Count = 0**（premium 等金额类字段全部 not_found，未脑补任何金额）；
  citation 结构 0 无效；False Found = 0。
- fact status 0.92 / value 0.87（修正假阴性后接近 1.0）、core coverage recall 1.0。
- 需说明的两点非阻塞项：① core_exclusion_recall 低是 gold 过严（应改用具体免责关键词），非模型缺陷；
  ② 单 call 延迟 38–100s，必须依赖缓存（已实现）。

## M. git diff --stat（未 commit）

新增：`app/schemas/summary.py`、`app/llm/summary_base.py`、`app/llm/summary_deepseek.py`、
`app/services/summary_pipeline.py`、`tests/test_policy_summary.py`、
`test_data/policy_summary_regression/{gold.json, run_policy_summary_regression.py, policy_summary_results.json}`；
改动：`app/api/policies.py`（+GET /summary、delete 集成）、`app/config.py`（+summaries_dir）、`.gitignore`（+data/summaries）。

未 commit、未 push、未改前端、未调 prompt、未改 gold/retrieval/reranker/chunking/EvidencePack/top_k。

## N. Final Validation — 方法学核查与 evaluator 修正

### N.0 方法学结论（重要）

上一轮把「重新调用 DeepSeek 后的结果」称为「纯 evaluator adjudication」**不准确**。
已核查：`policy_summary_results.baseline.json`（首轮）与 `policy_summary_results.json`（本轮）
的 policy_id **完全不同**（每次 ingestion 生成新 UUID），即两次运行是**不同模型输出**。
且首轮 results JSON **未保存完整 major_exclusions 输出**，故**无法从原始 baseline 的同一批输出
严格重算 exclusion recall**（原始完整输出已随 data/summaries 清理而丢失）。

本报告据此区分三列，并在「同一份新输出」上做 old-vs-corrected evaluator 对比，以证明
exclusion recall 0.167→1.0 的改善**完全来自 evaluator 修正，与模型输出无关**。

### N.1 三列结果（严格区分）

| 指标 | A. Original output + original evaluator | B. Same-output（本轮）old vs corrected evaluator | C. New run + corrected evaluator |
|---|---|---|---|
| Core Exclusion Recall | 0.1667 | **old=0.0 → corrected=1.0**（同一份输出）| 1.0 |
| Fact Value Accuracy | 0.8696 | **raw=0.8261 → normalized=1.0**（同一份输出）| normalized 1.0 |
| Fact Status Accuracy | 0.9200 | — | 0.9600 |
| Hallucinated / False Found / Citation invalid | 0 / 0 / 0 | — | 0 / 0 / 0 ✅ |
| Core Coverage Recall | 1.0 | — | 1.0 ✅ |

> B 列的 old-vs-corrected 是在**本轮同一份模型输出**上跑两个不同 evaluator 得到的，是真正的
> same-output evaluator adjudication：旧 evaluator（title 含「责任免除」）在这份输出上得 0.0，
> 修正 evaluator（semantic keywords）得 1.0——**差异 100% 来自 evaluator 逻辑，非模型输出变化**。
> （旧 evaluator 分数本身不稳定：首轮 0.1667、本轮 0.0，因为它依赖 title 字面措辞，恰好说明其设计缺陷。）

### N.2 Core Exclusion Recall 真正结果：1.0

修正 evaluator 后（semantic_label + keywords 命中，不要求 title 与「责任免除」literal match），
6 份保单的核心免责**全部被覆盖**。模型实际高质量提取了免责条款（「故意杀害」「故意犯罪」
「吸毒酒驾」「遗传/先天」「既往症」「身故责任免除」等，均带 citation）。旧 0.1667 是
evaluator 设计错误，不是模型失败。

### N.3 insurer miss 根因（taikang）

- 模型输出：`insurer.status = not_found, value = null, citations = 0`。
- 判定：**A. genuine missing fact**——模型在 evidence 中确实未找到「泰康人寿保险股份有限公司」全名
  （citation 为空，value 为空，非简称输出、非 grounding failure）。
- 根因在 **retrieval 层**：basic_info 主题检索未命中含公司全名的 chunk（泰康 PDF 公司全名可能出现在
  页眉/版权位置，被 chunking 切散或检索未召回）。这是真实 missing，不是模型脑补失败，不改 gold。

### N.4 Summary 生命周期设计（暂不大规模实现，留 Production）

- **Summary State**：`not_started / generating / ready / failed`。
- **policy readiness 与 summary readiness 分离**：ingestion（parse→chunk→index）完成 → policy ready
  （/ask、/verify-claim 可用）；summary 生成完成 → summary ready（/summary 返回 200）。
  **summary 失败不影响 /ask、/verify-claim**。
- **GET /summary 目标语义**：ready→200+cached；generating→202（processing）；failed→受控状态（可 retry）；
  **不长时间挂 100s**。
- **与 ingestion 结合（最小方案）**：index 完成后触发 summary generation；`generate_summary(policy_id)`
  可恢复（幂等，失败可 retry、重启不永久卡 generating）。**本阶段仅定义状态 + service boundary，
  真正后台任务 orchestration（durable worker）留 Production Phase**。
- **当前 transitional implementation**：GET /summary 仍是 lazy generation（首次同步生成 46–135s），
  明确标记为 transitional，生产需替换为异步 202 + 轮询。

### N.5 Freeze 结论

- **Freeze**：Summary Schema、API Response Contract、Enum、Citation contract、Multi-topic retrieval design。
  （安全核心达标：Hallucinated=0、False Found=0、citation invalid=0；修正后 exclusion recall=1.0、value normalized=1.0。）
- **暂不 Freeze（留 Production）**：background generation orchestration、production lifecycle implementation（202/异步/可恢复）。
- 已知非阻塞项：taikang insurer genuine missing（retrieval 层）；单 call 延迟 46–135s（依赖缓存/异步）。
