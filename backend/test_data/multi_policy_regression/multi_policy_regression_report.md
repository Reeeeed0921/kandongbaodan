# Phase 9.5 — 多保单回归报告（Multi-Policy Regression）

> 目标：验证当前 pipeline（上传 → Parser → Chunk → BGE-M3 → Milvus Hybrid → Reranker → EvidencePack → DeepSeek → Citation）对「不同保险公司 / 不同版式 / 不同险种」的真实公开保单是否稳定工作。
> 本报告只记录**真实系统在哪一层坏**，不因发现失败而立即修到测试通过。未改算法、未调 chunk_size、未改 benchmark、未 commit/push。

---

## 1. 语料（6 份官方条款 PDF）

| case_id | 公司 | 产品 | 类型 | 页数 | 大小 | native/OCR |
|---|---|---|---|---|---|---|
| cpic_jindian_rensheng | 中国太平洋人寿 | 金典人生重大疾病保险 | 重疾(终身) | 44 | 551KB | native |
| chinalife_zhengbao_hezuo | 中国人寿 | 国寿重大疾病保险(政保合作版)(A款) | 重疾(1年期) | 9 | 388KB | native |
| chinalife_kangning_xiangban | 中国人寿 | 国寿康宁相伴重大疾病保险 | 重疾(终身,120种) | 41 | 774KB | native |
| nci_dawanqu_chongji | 新华人寿 | 粤港澳大湾区深圳专属一年期重大疾病保险 | 重疾(1年期) | 14 | 660KB | native |
| taikang_anxin_gaoduan_yiliao | 泰康人寿 | 安心有约高端医疗保险 | 医疗(1年期) | 22 | 915KB | native |
| pingan_henghuang_jinsheng_nianjin | 中国平安 | 恒耀金生年金保险(分红型) | 年金(分红) | 8 | 693KB | native |

- **公司覆盖**：5 家（太平洋 / 国寿×2 / 新华 / 泰康 / 平安）。
- **险种覆盖**：重疾×4、医疗×1、年金×1。
- **版式覆盖**：短(8页)/长(44页)、多表格(金典人生/恒耀金生利益演示)、多级编号、均有。
- **扫描件**：未找到（官方电子条款均为原生文本 PDF，未发现扫描型样本）。

**官方来源 URL**（可追溯，见 manifest.json）：
- 太平洋：`https://www.cpic.com.cn/upload/resources/file/2023/07/12/73754.pdf`
- 国寿政保合作版：`https://www.e-chinalife.com/upload/resources/file/2021/05/10/45582.pdf`
- 国寿康宁相伴：`https://www.e-chinalife.com/upload/resources/file/productBasicInfo/baf323c2d99d4e78b9534b3c308b5421/100_国寿康宁相伴重大疾病保险条款.pdf`
- 新华大湾区：`https://static-cdn.newchinalife.com/ncl/pdf/20210524/635d7692-69e6-4a0c-8fa6-6eb1bb4668ed.pdf`
- 泰康安心有约：`https://www.taikanglife.com/uploader/pubProductFile/2024/02/23/62e18dc3-2499-439f-9638-5ee782e10b55.pdf`
- 平安恒耀金生年金：`https://life.pingan.com/ilife-home/product/getPlanClausePdf?planCode=2071&versionNo=2071-3&attachmentType=1`

> 说明：其中两家 URL 来自官方站点直链（太平洋/新华/泰康为官网资源路径），国寿/平安为官网产品条款披露接口。均无第三方转载、无个人身份信息。

---

## 2. 第一层 — 上传测试：6/6 全部成功

`POST /api/v1/policies/upload`（multipart，字段 `file`）6 份全部 HTTP 200。中文文件名、空格、括号、不同大小（388KB–915KB）均未导致失败。

## 3. 第二层 — Parser / OCR

6/6 解析成功（HTTP 200）。全部 `needs_ocr=false`（原生文本，总字符数均 > 200）。解析时长 0.04s–8.66s（金典人生 8.66s 略长，系表格页处理）。

- 中文乱码：**未发现**（抽样各份首页/目录/释义页文本正常）。
- 页码错乱 / 空页 / 表格完全不可读：**未发现**（6 份 empty_pages 均 0）。

## 4. 第三层 — Chunk（800/120 baseline）

6/6 分块成功。chunk_count：77 / 17 / 77 / 23 / 48 / 13，共 **255 chunks**。indexed_chunks 与 chunk_count 完全一致。

## 5. 第四层 — Index + Policy Isolation

- BGE-M3 dense+sparse → hybrid Milvus：6/6 索引成功，`entity count == chunk_count`。
- **Policy isolation**：对 6 份各自检索，返回 chunk 全部属于本 policy，**无跨保单泄漏**。

## 6. 检索回归（18 题，Dense + RRF + Cross-Encoder Reranker）

18 题（每份 3 问：Direct / Colloquial / Detail，均来自对应 PDF 实际内容）。

| 指标 | Dense (top10) | Hybrid+Rerank (top5) |
|---|---|---|
| 完成题数 | 18/18 | 12/18 |
| Hit@1 | 0.611 | 0.750 |
| Hit@3 | 0.889 | 0.917 |
| Hit@5 | 0.944 | 0.917 |
| MRR | 0.745 | 0.806 |
| Recall@5 | 0.870 | 0.847 |

**各 policy 单独（dense Hit@5）**：cpic 3/3、chinalife_9p 3/3、chinalife_41p 2/3、nci 3/3、taikang 3/3、pingan 3/3。

### 关键失败点

1. **Reranker 超时（延迟瓶颈）**：6/18 题 hybrid_rerank 读超时（>180s），集中在 **泰康医疗险（3 题）+ 平安年金（3 题）**。CPU 上 `bge-reranker-v2-m3` 对这些查询的 10 候选重排过慢。
2. **Reranker 降权 miss**：`cpic-Q2`（「这份保险一份要多少钱？」）dense 命中 rank1，但 reranker 将正确 chunk 降出 top5 → 重排反而变差。
3. **chinalife_41p-Q3**（基本保险金额）dense 未命中——该题 gold anchor 偏弱，属 gold 精度问题，不必然代表检索系统缺陷。

## 7. RAG 回归 — ❌ 阻塞（缺 DeepSeek API Key）

6 次真实 DeepSeek 调用、EvidencePack、citation 核查**无法执行**：环境中无 `DEEPSEEK_API_KEY`（无 `.env`、无环境变量，`DeepSeekAnswerGenerator` 构造时 fail-fast）。

## 8. Citation 人工核查 — ❌ 阻塞（依赖 RAG 输出）

同上，无 RAG 回答可核查。

## 9. 表格观察

金典人生（给付比例表）、恒耀金生年金（利益演示表/红利）等含大量表格。本次 parser→chunk 流程**未发现表格整体乱码或不可读**（表格被展开为连续文本，语义基本保留）。**未做**专项「退保计算 / 现金价值表」数值问答，因此表格信息是否在检索/生成环节被保真，标记为 `table_parsing_pending`（不立即修）。

## 10. Flutter Simulator — ⏳ 待人工验证

按计划选 2 份最差异样本（1 份 native 短 PDF + 1 份复杂长 PDF）在 iOS Simulator 手动点选上传。上一阶段已验证 file_selector 上传链路端到端可用；本轮 6 份均通过 API 上传成功，剩余 2 份的手动点选需用户在模拟器完成。

## 11. 结论摘要

- **表现最好**：中国人寿政保合作版（Hit@1=1.00）、国寿康宁相伴 / 新华大湾区（Hit@3=1.00）。
- **表现最差 / 最需关注**：**泰康安心有约高端医疗 + 平安恒耀金生年金** —— 二者触发 reranker 超时（医疗险术语密集、年金利益演示表）。
- **系统性瓶颈定位**：`cross-encoder reranker（bge-reranker-v2-m3, CPU）` 是当前最脆弱的层（延迟 + 偶发降权）。
- **overfitting 到 pingan_1810**：未观察到明显 overfitting（本回归未含 pingan_1810，dense 检索对 6 份新保单 Hit@5=0.944，泛化良好）。

## 12. 测试与代码状态

- `flutter analyze`：8 条既有 info/warning，无新增（本轮未改 Flutter 代码）。
- `flutter test`：17 通过 + 1 跳过（与本轮无关，未重跑）。
- 后端 `pytest`：未重跑（本轮只通过 API 驱动，未改后端代码）。
- `git diff --stat`：新增 `test_data/multi_policy_regression/`（manifest.json、run_ingestion.py、run_retrieval.py、ingestion_results.json、retrieval_results.json、本报告、results.json）。PDF 二进制已被 `.gitignore` 覆盖（`test_data/**/*.pdf`）。

**未 commit、未 push。**
