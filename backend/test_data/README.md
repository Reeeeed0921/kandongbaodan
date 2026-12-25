# test_data — Golden Documents（黄金回归测试文档）

> 本目录 **不是正式业务数据**，与 `data/`（`data/uploads`、`data/parsed`）完全隔离。
> 它只用于 **解析 / OCR / Chunk / Retrieval / RAG** 等阶段的长期回归测试。

## 目录约定

```
test_data/
├── README.md
├── golden_documents/
│   └── pingan_1810/
│       ├── original/                 # 官方原件，只读，禁止测试过程修改
│       │   └── pingan_1810_original.pdf
│       ├── derived/                  # 由 original 派生，可随时用脚本重生成
│       │   ├── pingan_1810_scanned.pdf   # image-only（rasterize）
│       │   └── pingan_1810_mixed.pdf     # native + scanned 混合
│       └── expected/                 # 稳定断言（来自真实文件实时抽取，非硬编码）
│           ├── metadata.json
│           └── anchor_phrases.json
└── future/                           # 预留：后续 Chunk / Retrieval / RAG 测试材料
    └── .gitkeep
```

三栏职责：

| 目录        | 内容                         | 可被修改？            | 说明 |
|-------------|------------------------------|-----------------------|------|
| `original/` | 从保险公司官网下载的公开 PDF | **否（只读）**        | 测试不得改写；sha256 记录于 `expected/metadata.json` |
| `derived/`  | 由 original 派生的测试版本   | 是（可重生成）        | 用 `scripts/build_golden_documents.py` 复现 |
| `expected/` | 稳定断言信息                 | 仅当真实文件变化时才更新 | metadata / anchor 均从真实文本抽取 |

## 新增一份 golden document 时

1. 在 `golden_documents/<document_id>/` 下建 `original/`、`derived/`、`expected/` 三栏。
2. 把官方公开原件放进 `original/`，**不要改动它**。
3. 记录来源 URL、下载日期、原始文件名、是否公开官方文档、用途、是否允许重生成 derived。
4. 运行 `python scripts/build_golden_documents.py` 生成 `derived/` 与 `expected/`（脚本自动抽取真实 page_count / sha256 / anchor phrases）。
5. 把该文档的元信息补进本 README 的「Golden Documents 清单」。

---

## Golden Documents 清单

### pingan_1810

| 字段 | 值 |
|------|----|
| document_id | `pingan_1810` |
| 公司 | 中国平安人寿保险股份有限公司 |
| 产品 | 《平安附加重疾豁免保险费（A）重大疾病保险》 |
| 险种代码 | 1810 |
| 版本 | 1810-1 |
| 文档类型 | `insurance_clause`（保险条款） |
| 来源 | 官方公开文档 |
| 来源 URL | https://life.pingan.com/ilife-home/product/getPlanClausePdf?attachmentType=1&planCode=1810&versionNo=1810-1 |
| 域名验证 | `life.pingan.com` 解析至平安官方 IP 段；非第三方转载 |
| 下载日期 | 2026-09-17 |
| 原始文件名 | `pingan_1810_original.pdf` |
| 是否公开官方文档 | 是 |
| 是否第三方转载 | 否 |
| 用途 | parser / OCR / chunk / retrieval / RAG 回归基线 |
| 允许重新生成 derived | 是（用 `scripts/build_golden_documents.py`） |
| SHA256 | `100163c23510dd9d23e903e6e339675b7ae3561b95deb382b52272d231820f2f` |
| 实际页数 | 33（以真实 PDF 为准；若官方更新条款导致变化，更新 metadata 即可） |

> 隐私与合规：本目录只存放**公开可合法获取**的官方测试资料，**绝不**放入任何用户私人保单。

---

## derived 文件生成

```bash
# 在 conda 环境 kandongbaodan（含 pymupdf）下执行
python scripts/build_golden_documents.py
```

脚本行为：
- 读取 `original/pingan_1810_original.pdf`（只读）。
- `scanned`：把真实条款体页（real pages 4/5/6）rasterize 成图片后重组成 image-only PDF。
- `mixed`：native 页（保留文本层）+ scanned 页（rasterize）交替，共 3 页。
- 实时抽取真实 `page_count / sha256 / anchor_phrases` 写入 `expected/`，不硬编码。

> 若 `original/` 缺失，可加 `--download` 由官方 URL 重新获取原件（需网络；个别环境可能被反爬拦截，此时手动下载放入 `original/` 即可，sha256 须与 `metadata.json` 一致）。

## 测试如何使用

- 结构/断言类测试始终运行（校验 page_count、sha256、native 文本锚点、derived 文件存在）。
- 真实 OCR 回归测试用 `pytest -m ocr_smoke` 门控（依赖 paddleocr + paddlepaddle，且首次需下载模型）。
- 测试代码直接读取 `test_data/golden_documents`，**不**把二进制 PDF 写进 pytest 临时 fixture。
- 正式 `data/` 目录在测试期间保持空净（仅 `.gitkeep`）。
