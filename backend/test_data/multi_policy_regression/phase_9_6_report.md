# Phase 9.6 — SiliconFlow Cloud Reranker + 18-query Reranker Benchmark

## 1. 实现：SiliconFlowReranker

新文件 `app/reranking/siliconflow.py`，实现既有 `Reranker` 抽象（`rerank(query, candidates, top_k)`），
**上层 RetrievalPipeline 接口未做任何修改**（仅 factory 新增一个 provider 分支）。

- Endpoint：`POST https://api.siliconflow.cn/v1/rerank`
- Model：`BAAI/bge-reranker-v2-m3`
- 请求体：`{"model", "query", "documents":[...], "top_n": candidate_count, "return_documents": false}`
- Key：只从 `os.getenv("SILICONFLOW_API_KEY")` 读取；**未写入任何源文件/测试/报告/Git**
- 只发送 query + 已召回的 candidate chunk 文本，**绝不发送整份 PDF**

## 2. 错误处理（item 6）— 全部实现并有单测覆盖

connect timeout / read timeout / network_error / 401·403 auth_error / 429 rate_limited /
5xx server_error / 其他 4xx http_error / malformed JSON / invalid index / duplicate index /
missing_api_key。

## 3. 失败策略（item 7）— 已验证，不回落本地模型

实测（假 key 触发 401）：
```
fallback: True   last_error: auth_error: HTTP 401   last_latency_s: 0.647
returned: [('c0',1), ('c1',2), ('c2',3)]   # RRF 原始顺序，未加载本地模型
```

## 4. 真实 smoke（item 9，gated）— ✅ PASSED

`KDBD_SILICONFLOW_RERANKER_SMOKE=1` + 真实 key：API 成功（200）、rank 顺序正确
（最相关 chunk 排 rank1）、metadata 映射正确、latency 正常、**无 key 泄漏**（断言通过）。

## 5. 18-query Benchmark（item 10）— A / B / C 全部真实完成

复用 Phase 9.5 完全相同的 6 policies / 18 queries / gold；未改 query / gold / chunking /
embedding / Milvus / RRF / candidate_k。进程内直调（规避 HTTP 超时）。

| | n | Hit@1 | Hit@3 | Hit@5 | MRR | Recall@5 |
|---|---|---|---|---|---|---|
| **A Dense baseline** | 18 | 0.611 | 0.889 | 0.944 | 0.745 | 0.870 |
| **B Local BGE Reranker** | 18 | **0.778** | 0.944 | 0.944 | **0.843** | 0.870 |
| **C SiliconFlow Cloud** | 18 | 0.667 | 0.944 | **0.944** | 0.796 | **0.898** |

### 云端延迟（18 次真实调用）
| avg | P50 | P95 | max | min |
|---|---|---|---|---|
| 0.919s | 0.893s | 1.259s | 1.259s | 0.798s |

### 可观测性
`api_key_present=True`、`call_count=18`、**fallback_count=0**、**timeout_count=0**、**http_error_count=0**

### 各 policy（Hit@1 / Hit@5）
| policy | A | B | C |
|---|---|---|---|
| cpic 金典人生 | 0.667 / 1.000 | 0.667 / 0.667 | 0.667 / 0.667 |
| chinalife 政保合作版 | 0.667 / 1.000 | 1.000 / 1.000 | 0.667 / 1.000 |
| chinalife 康宁相伴 | 0.333 / 0.667 | 0.667 / 1.000 | 0.667 / 1.000 |
| nci 大湾区 | 0.333 / 1.000 | 0.667 / 1.000 | 0.333 / 1.000 |
| taikang 安心有约 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| pingan 恒耀金生 | 0.667 / 1.000 | 0.667 / 1.000 | 0.667 / 1.000 |

## 6. 特别追踪（item 11）

### Phase 9.5 曾超时的 6 题 → Cloud 全部完成 ✅
| qid | A dense | B local | C cloud | C latency |
|---|---|---|---|---|
| tk-Q1 | 1 | 1 | **1** | 0.842s |
| tk-Q2 | 1 | 1 | **1** | 0.836s |
| tk-Q3 | 1 | 1 | **1** | 0.895s |
| pa-Q1 | 1 | 2 | **2** | 0.889s |
| pa-Q2 | 1 | 1 | **1** | 1.259s |
| pa-Q3 | 3 | 1 | **1** | 0.893s |

**6/6 全部完成，无超时。**（且 Cloud 在 pa-Q3 上把 dense rank3 救回 rank1。）

### cpic-Q2 → 云端同样 miss ⚠️
| | A dense | B local | C cloud |
|---|---|---|---|
| cpic-Q2 | **1** | None（降权出 top5） | **None（同样降权出 top5）** |

**关键结论**：同一个 `bge-reranker-v2-m3`，云端也把 dense rank1 的正确 chunk 降出 Top5。
这说明它是**该模型在此类 query 上的固有行为**，不是 local 实现/量化的锅，
也不是换云端就能修掉的——要改需动 reranker 之外的策略（本轮禁止）。

## 7. Item 13 四项判断

**A. Cloud 是否解决 >180s timeout？→ 是。**
18/18 完成，max 1.259s，timeout=0、fallback=0、http_error=0。
补充修正：Phase 9.5 那个 >180s 主要是 HTTP 请求层问题（进程内 local 单次仅 ~6.5–7s），
但 Cloud 仍把端到端重排从 ~7s 压到 ~0.9s（约 7×），并彻底消除 HTTP 超时。

**B. Cloud Hit@5 是否 >= Dense 0.944？→ 是，等于 0.944。**
且 Recall@5（0.898）略优于 Dense（0.870）与 Local（0.870）。

**C. Cloud 与 Local 同模型为何有差异？→ 运行时差异，非模型不同。**
同名模型（bge-reranker-v2-m3）但服务栈不同：本地 FlagEmbedding/CPU fp32，
云端为厂商自有 serving（可能 fp16/量化、batch、tokenizer 版本不同）。
更关键是**长中文条款易超 max_length（512 token），两端截断策略可能不同**，
长尾 chunk 的分数因此漂移。差异幅度很小（Hit@1 0.667 vs 0.778、MRR 0.796 vs 0.843），
符合数值精度/截断差异的量级。旁证：cpic-Q2 被**两端同时** miss，说明模型行为一致。

**D. 是否适合作为 production default？→ 建议是，但需接受两点代价。**
- 收益：消除延迟瓶颈（0.9s vs 6.5–7s）、启动不再加载 2.6GB 模型、
  Hit@5 持平（0.944）、Recall@5 更优（0.898）、稳定性好（0 错误/超时/fallback）。
- 代价：① Hit@1/MRR 略低于本地（0.667/0.796 vs 0.778/0.843）；
  ② **合规/隐私**：条款文本要发往第三方 API，需 PII 脱敏与数据合规审查
  （Phase 7B spec 已标注「本阶段不实现脱敏系统」）。
- 结论：技术上 benchmark 通过（A、B 均为是），按 item 14 已切为生产默认；
  但上面两项代价建议纳入上线前决策，特别是隐私合规。

## 8. 生产默认值（item 14）— 已切换 ✅

`settings.reranker_provider` 默认改为 **`"siliconflow"`**。
`LocalBGEReranker` 保留为 offline baseline；本地实现本身是惰性加载，
provider=siliconflow 时生产启动**不会加载其 2.6GB 模型**。

## 9. 最终检查（item 15）

- `pytest`：**179 passed / 2 failed / 10 skipped**（切换默认 provider 前后结果一致）
  - 2 个失败均为 `test_*_no_pollution_of_real_data_dirs`：Phase 9.5 真实 ingestion
    把 6 份 policy 写入 `data/uploads`+`data/parsed` 所致，**与 Phase 9.6 代码无关**。
- `pip check`：**No broken requirements found.**（已显式声明 `requests>=2.31.0`）
- secret 扫描：`git grep` 未命中任何硬编码 key；key 仅以环境变量注入运行，
  **未写入任何源文件/配置/测试/报告/Git**。
- 单元测试 `tests/test_siliconflow_reranker.py`：23 passed（默认全 mock）+ 真实 smoke 通过。

**未 commit、未 push。**
