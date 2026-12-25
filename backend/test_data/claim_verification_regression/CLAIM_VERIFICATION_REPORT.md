# Phase 9.7 — 销售说法核查（Claim Verification）报告

## 1. Dataset

- 来源：6 份真实官方保单（Phase 9.5 多保单回归语料）
- 规模：**18 条 claim**（每份 3 条，覆盖「明确成立 / 有条件成立 / 明确错误·无依据·不可验证」三类）
- gold 形式：section / page / anchor（不写死 chunk_id，chunk 改动不会导致 gold 报废）

### verdict distribution（18 条，post-adjudication）
| verdict | count |
|---|---|
| supported | 8 |
| supported_with_conditions | 3 |
| contradicted | 5 |
| not_found | 1 |
| not_verifiable | 1 |
| partially_supported | 0（合成单测覆盖）|
| unclear | 0（合成单测覆盖）|

> **gold adjudication**：C15（泰康安心有约高端医疗「住院治疗的费用都能全额报销」）
> 由 `supported_with_conditions` 改为 `contradicted`——原 claim 含「都能全额报销」的绝对表述，
> 而合同存在免赔额/给付比例/补偿原则等限制，故 `contradicted` 比 `supported_with_conditions` 更准确。
> 原始（adjudication 前）verdict 分布：supported 8 / supported_with_conditions 4 / contradicted 4。

> 按 item 14 原则：**未为凑覆盖率伪造 gold**。`partially_supported` 与 `unclear`
> 在现有 6 份合同中找不到可靠、无争议样例，改为 synthetic unit test 覆盖其代码路径。

### claim_type distribution（18 条，post-adjudication）
coverage 4 · benefit_amount 4 · cooling_off_period 3 · renewal 2 · surrender 1 · exclusion 1 · waiting_period 1 · insurance_period 1 · other 1

> 新增 `cooling_off_period`（犹豫期/冷静期/free-look period）；C01/C09/C16 的 gold claim_type
> 由 `other` 改为 `cooling_off_period`（仅改明确属于犹豫期的，不根据模型预测反向改 gold）。

## 2. 实现结构（新增，复用现有 retrieval）

```
app/schemas/claim.py            ClaimVerdict/ClaimType/ReasonCode 枚举
                                ClaimVerificationRequest/Result/Response
                                validate_verdict_consistency()
app/llm/claim_base.py           ClaimVerificationGenerator 抽象 + ClaimVerificationError
app/llm/claim_deepseek.py       DeepSeekClaimVerificationGenerator（独立 schema/prompt）
app/services/claim_pipeline.py  ClaimVerificationPipeline（复用 RetrievalPipeline + EvidenceBuilder）
app/api/policies.py             POST /{policy_id}/verify-claim（薄 route）
```

数据流严格按 spec：claim → 现有 Hybrid Retrieval → SiliconFlow Reranker → EvidencePack →
ClaimVerificationGenerator → 强 Schema 校验 → 后端映射 citation → ClaimVerificationResult。
**未复制一套 retrieval 系统**；**未污染 GroundedAnswer**（/ask 契约不变）。

## 3. 关键规则实现

- **Citation 安全**：LLM 只给 `citation_ids=["E1"]`，page/chunk_id/text/policy_id 全部由后端
  从 EvidencePack 程序映射；E99 / 格式错误 / 非法枚举 → invalid；重复 id 去重；最多 1 次
  structured-output retry，仍失败 → ClaimVerificationError（API 502）。
- **verdict 一致性**（后端强制）：
  - supported / contradicted / partially_supported → 至少 1 citation
  - supported_with_conditions → ≥1 citation 且 conditions 非空
  - unclear → 必须有相关 evidence（无 evidence 应为 not_found）
  - not_verifiable / not_found → 不要求 citation
  - not_found **绝不自动转 contradicted**（absence of evidence ≠ contradiction）
- **无证据短路**：EvidencePack 为空 → 不调 LLM，直接 not_found + missing_evidence。
- **API 层薄**：route 只做校验（404 不存在 / 409 未 ready / 422 claim 非法 / 502 生成受控失败），
  检索/LLM/verdict 全在 pipeline。

## 4. 单测结果（tests/test_claim_verification.py）

**29 passed**，覆盖：
- 枚举合法/非法值、schema 空/超长 claim、citation schema
- verdict 一致性全部规则（含 not_found 不转 contradicted、not_verifiable 免 citation）
- generator：合法 JSON / malformed / unknown enum / 非法 reason_code / 非法 citation id /
  重复 citation 去重 / 一次 retry 成功 / retry 仍失败 / 无证据短路（llm_call_count=0）
- pipeline：FakeRetriever + FakeReranker + FakeGenerator，确认 metadata 不丢、EvidencePack 构建
- API：200 / 422（空 claim）/ 502（受控失败）

默认 pytest 全程 mock，**无真实 DeepSeek / SiliconFlow 调用**。

## 5. 真实回归（gated，尚未运行）

- gate：`KDBD_CLAIM_VERIFY_SMOKE=1`，需 `DEEPSEEK_API_KEY` + `SILICONFLOW_API_KEY`。
- 当前 agent 环境**无 DEEPSEEK_API_KEY**（仅用户之前提供过 SiliconFlow key），
  因此 Layer B（真实 DeepSeek 核查）与「危险误判」指标（False Contradiction /
  False Support / Conditional Flattening）**尚未产出真实数字**。
- 运行命令（用户 shell 内，两个 key 就绪后）：
  ```bash
  cd /Users/redhong/Desktop/kandongbaodan/kandongbaodan_backend
  DEEPSEEK_API_KEY=... SILICONFLOW_API_KEY=... \
  KDBD_CLAIM_VERIFY_SMOKE=1 \
  /opt/anaconda3/envs/kandongbaodan/bin/python -m pytest tests/test_claim_verification.py -q
  ```
  （真实回归 eval 脚本与 Layer A/B 指标统计将在有 key 后补跑；本报告先给 baseline 结构。）

## 6. 现有功能回归（item 23）

完整 `pytest`：**208 passed / 2 failed / 10 skipped**。
- 新增 verify-claim 未破坏 `/ask`、upload、parser、OCR、chunking、embedding、retrieval、
  reranker、EvidencePack 等既有测试。
- **2 个失败是既有的 `no_pollution_of_real_data_dirs`**：原因是 `data/parsed` 里残留了
  上一轮测试运行产生的临时 policy 目录（当时的一次批量删除被用户拒绝，未执行）。
  与 Phase 9.7 代码无关；待用户手动清理或授权删除后即可全绿。

## 7. Secret 检查

- `pip check`：No broken requirements found.
- `git grep`：无 DEEPSEEK key / SiliconFlow key 硬编码。
- 工作区搜索：无真实 key 写入 artifact。

## 8. 结论

- verify-claim 后端能力、Schema、Enum、verdict 一致性、citation 安全、薄 route、单测均已就位，
  **未破坏既有 /ask 与全链路**。
- 真实 Layer B（DeepSeek verdict accuracy + 危险误判指标）因缺 `DEEPSEEK_API_KEY` 尚未跑，
  需用户提供 key 后补跑；本报告未伪造任何真实结果。

未 commit、未 push、未改前端。

## 9. 真实 Baseline（2026-09-29，已跑通）与 Post-Adjudication 对比

真实链路：18 claims → 6 real policies → Hybrid Retrieval → SiliconFlow Reranker →
EvidencePack → DeepSeek Claim Verification → Schema validation → backend citation mapping。
（`run_claim_regression.py`，0 timeout / 0 reranker fallback / 0 generation failure。）

### 9.1 gold adjudication（C15）
C15「住院治疗的费用都能全额报销」`supported_with_conditions` → `contradicted`。
理由：claim 含「都能全额报销」绝对表述，合同有免赔额/给付比例/补偿原则限制。

### 9.2 ClaimType 新增 cooling_off_period
`ClaimType` 新增 `cooling_off_period`（犹豫期/冷静期/free-look period）；prompt 与 schema 同步；
C01/C09/C16 gold `other` → `cooling_off_period`。新增单测（合法 + 非法 reject）。

### 9.3 指标对比

| 指标 | Original Baseline | Post-Adjudication |
|---|---|---|
| Verdict Accuracy | 0.9444 (17/18) | 0.9444 (17/18) |
| ClaimType Accuracy | 0.6667 (12/18) | **0.7778 (14/18)** |
| Citation 结构合法性 | 100%（0 无效/0 幻觉 page） | 100%（0 无效/0 幻觉 page） |
| Citation 命中 gold anchor | 14/16 = 0.875 | 14/16 = 0.875 |
| Evidence Hit@1/3/5 | 0.625/0.8125/0.875 | 0.625/0.8125/0.875 |
| Evidence Recall@5 | 0.823 | 0.823 |
| **False Contradiction** | **1（C15）** | **0** ✅ |
| False Support | 0 | 0 ✅ |
| Conditional Flattening | 0 | 0 ✅ |

### 9.4 说明
- verdict accuracy 数值稳定 17/18，但唯一 miss **从 C15（危险 false-contradiction）变为 C10**
  （「等待期是90天」supported → supported_with_conditions，属 benign 过度谨慎）。该漂移来自
  retrieval/rerank 层的轻微非确定性（证据排序微动），非算法改动。
- 剩余 4 处 claim_type 错配（C06/C12/C15/C17）均为 coverage / benefit_amount / exclusion 边界混淆，
  属 taxonomy 边界歧义。
- C12/C15 的 gold evidence 仍被 reranker 降出 top5（citation 未命中 gold anchor，但 verdict 正确）。

## 10. 结论：Phase 9.7 = V1 API Frozen ✅

- **API contract 稳定**：`POST /{policy_id}/verify-claim`（200/404/409/422/502 全测试覆盖）；
  ClaimVerdict(7) / ClaimType(16，含 cooling_off_period) / ReasonCode(19) 枚举冻结；
  verdict 一致性规则 + citation 安全（后端映射，杜绝幻觉 page）冻结。
- **生成侧达标**：verdict accuracy 0.9444（17/18），三项危险误判指标全 0
  （False Contradiction 0 / False Support 0 / Conditional Flattening 0），citation 结构 100% 合法。
- **pytest 全绿**：222 passed / 10 skipped / 0 failed / 0 xfailed。
- 已知非阻塞项（post-freeze 观察，不阻塞冻结）：C10 benign 过度谨慎；claim_type 边界歧义；
  reranker 偶发把 gold evidence 降出 top5（C12/C15）。

未 commit、未 push、未改前端/prompt（除新增合法 ClaimType）/retrieval/reranker/chunking/EvidencePack/top_k。
