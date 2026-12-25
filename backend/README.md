# 看懂保单后端

基于 FastAPI 的 Python 服务，提供账号与保单归属、PDF 解析与 OCR、条款检索、摘要与问答、理赔核验及雷达发现等能力。前端位于 [`../frontend/`](../frontend/README.md)，后端专题文档统一放在 [`../docs/backend/`](../docs/backend/README.md)。

## LLM

后端通过 OpenAI 兼容接口调用 DeepSeek。各功能共用 `DEEPSEEK_MODEL`，具体实现见 [app/llm](app/llm/)。

| 功能 | 模型处理的内容 | 实现 |
| --- | --- | --- |
| 保单摘要 | 根据条款证据整理保障、限制和待核实事项 | [摘要生成](app/llm/summary_deepseek.py) |
| 条款问答 | 结合用户问题和检索到的条款片段生成回答 | [问答生成](app/llm/deepseek_provider.py) |
| 销售说法核验 | 对照保单证据判断说法是否有依据 | [说法核验](app/llm/claim_deepseek.py) |
| 保险雷达 | 筛选抓取的文章，解释事件与保单的关联 | [文章筛选](app/llm/radar_discovery.py)、[关联解读](app/llm/radar_explanation_deepseek.py) |

### 配置与验证

1. 在仓库根目录执行 `cp -n backend/.env.example backend/.env`。已有文件时直接编辑，保留其他业务配置。
2. 在后端 `.env` 中填写自己的 `DEEPSEEK_API_KEY`，核对以下配置并重启后端。已导出的同名环境变量优先。请勿将密钥提交到 Git 或写入前端。

```dotenv
LLM_PROVIDER=deepseek
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_API_KEY=
```

3. 使用完整 Mac 包时，运行根目录的 `检查运行环境.command`。脚本会联网查询模型列表及账户余额。请明确设置模型名，因为省略时[后端](app/config.py)默认使用 `deepseek-v4-pro`，而[检查脚本](../scripts/mac/mac_runtime.py)默认检查 `deepseek-flash`。若模型不可用，请改为账户支持的模型 ID。
4. 用公开条款提问，例如“这份合同的等待期是多久？请标出页码”。对照原文核对答案与引用。环境检查只验证连接和配置，实际生成可能产生费用。

### 外部服务与数据范围

- **DeepSeek** 会收到生成所需的问题、待核验说法、条款证据或雷达材料。雷达另用 [Search 和 Fetch](app/services/radar_web.py) 发送搜索词和网页地址。`DEEPSEEK_SEARCH_API_KEY`、`DEEPSEEK_FETCH_API_KEY` 留空时复用主密钥。
- **检索重排** 默认使用 SiliconFlow 的 `BAAI/bge-reranker-v2-m3`。启用云端重排需配置 `SILICONFLOW_API_KEY`，查询和候选片段会发往该服务。要在本机重排，可准备对应权重并设置 `RERANKER_PROVIDER=local_bge`。
- **测试范围** 设为 `LLM_PROVIDER=fake` 只会替换[问答生成器](app/llm/factory.py)。摘要、核验、雷达和检索重排仍可能联网。测试请使用公开或脱敏材料。

## 支付宝网页收款

已接入官方 `alipay-sdk-python`，提供网页下单、交易查询、关闭、退款、退款查询、异步通知和支付结果页。安装或更新后端依赖后重启服务。

本地沙箱体验入口为 <http://127.0.0.1:8001/api/v1/payments/alipay/experience>，结果页为 <http://127.0.0.1:8001/api/v1/payments/alipay/return>。体验入口仅在沙箱环境开放，使用 0.01 元沙箱资金，不代表实际商品定价。沙箱应用和密钥由服务端直接读取本目录下仅当前用户可读的 `.alipay-sandbox.json`，不要复制到前端、源码或 `.env`。浏览器发起付款后，页面渲染并提交支付宝 HTML 表单。

业务接入使用以下接口，均位于 `/api/v1/payments`：

| 接口 | 用途和权限 |
| --- | --- |
| `GET /catalog` | 查看服务端已配置的商品 |
| `POST /orders` | 登录用户下单；传 `sku` 和唯一 `idempotency_key`，金额由服务端目录决定 |
| `GET /orders/{id}` | 仅订单所属登录用户可查，主动向支付宝核对 |
| `POST /orders/{id}/close` | 仅订单所属登录用户可关闭；先查单，已付款拒绝关闭 |
| `POST /orders/{id}/refund` | 支付管理员退款；传 `out_request_no`、字符串 `amount`、`reason` |
| `GET /refunds/{id}` | 支付管理员查询同一退款请求号的结果 |
| `POST /alipay/notify` | 支付宝表单通知；官方 SDK 验签后核对应用、商家、订单与金额，返回纯文本 `success` 或 `fail` |
| `GET /alipay/return` | 回跳结果页；先验签或以浏览器绑定订单定位，再主动查单 |

业务商品通过环境变量 `ALIPAY_PRODUCTS_JSON` 指定，例如 `{"your_sku":{"subject":"商家确认的商品名称","amount":"1.00"}}`。示例仅说明格式；未配置时目录为空，不能创建业务订单。下单返回 `payment_html`；网页须将其作为 HTML 表单渲染，查找 `form` 并调用 `form.submit()`，不能将这段 HTML 当作网址跳转。请求应包含当前用户的 Bearer 登录凭证，并使用 `credentials: 'include'` 保留同浏览器的结果查询 cookie。已有付款页之外的 Web 前端需将本页流程接入其商品界面。

默认 `ALIPAY_ENV=sandbox`。真实生产需显式配置 `ALIPAY_ENV=production`、同一生产应用的 `ALIPAY_APP_ID`、`ALIPAY_APP_PRIVATE_PKCS_KEY`（原始 PKCS#1）、`ALIPAY_PUBLIC_KEY`、`ALIPAY_SELLER_ID`，并将 `ALIPAY_PUBLIC_BASE_URL` 设为实际部署的 HTTPS 后端来源地址。该地址必须能访问已实现的结果路由。沙箱中未指定来源时使用当前 `API_HOST` 与 `API_PORT`；本项目启动器使用 `127.0.0.1:8001`。支付管理员使用独立的 `ALIPAY_ADMIN_TOKEN` 作为 Bearer 凭证；不要把它交给普通前端用户。

`ALIPAY_NOTIFY_URL` 可选；配置时必须是支付宝可访问的公网 HTTP/HTTPS 地址，路径为 `/api/v1/payments/alipay/notify`。未配置时下单省略此字段，服务端仍主动查单。订单、通知去重、已付款凭据和退款记录持久化到 `DATA_DIR/payments.sqlite3`；后台任务每 15 秒检查到期的未决订单，查询错误按持久化退避计划重试，服务重启后继续恢复；浏览器关闭不会取消核对。未知或待支付状态不会当作付款成功。

退款管理员应先确认业务退款资格。新的一笔退款使用新 `out_request_no`；同一笔超时重试必须复用原编号、金额和原因。累计已成功及结果未明的退款不能超过原订单金额。`fund_change=N` 或未知结果保留处理中，通过同一请求号查询（至少间隔 10 秒），仅明确成功才标为已退款。支付凭据只记一次；实际会员权益或保单服务的交付规则应按商家已确认商品在业务层消费这些凭据，当前没有自动设定商业套餐。

本地验证覆盖验签失败、篡改金额、商家与订单归属、重复通知、退款事件、未决状态、重启恢复、退款超额与重试、管理员边界和回跳页面。沙箱真实付款由体验入口进行；本地验证与取得支付表单均不代表买家已经完成付款，生产参数及实际结果确认链路需在部署环境验证。

## Mac 本地运行

本交接包自带 Apple 芯片和 Intel Mac 的 Python 3.11、离线依赖及模型资源，入口位于项目根目录：

1. 首次使用，双击 `首次安装.command` 准备对应芯片的环境。
2. 双击 `检查运行环境.command` 检查依赖、模型文件及 API 配置。
3. 需要验证真实 OCR 和向量检索时，双击 `检查真实模型.command`。
4. 双击 `启动看懂保单.command` 同时启动前后端。

环境和真实模型检查会检查外部 API 的连接及配置；运行摘要、问答、雷达联网等功能可能使用团队配置的外部服务。`/health` 返回成功只表示 HTTP 服务在线。

前端地址为 <http://127.0.0.1:8080/>，后端交互式接口文档为 <http://127.0.0.1:8001/docs>，健康检查为 <http://127.0.0.1:8001/health>。

只启动后端时，完成首次安装后，在项目根目录运行：

```bash
.local/current/bin/python3 backend/run_backend.py --port 8001
```

运行入口会使用包内环境和原生运行库。离线资源的归档、依赖锁及安装文件见 [`../runtime/`](../runtime/README.md)，引导脚本见 `../scripts/mac/`。

## 配置与数据

本地配置保存在 `backend/.env`，变量模板是 `.env.example`。已有 `.env` 请保留；仅在文件缺失时根据模板新建并填写密钥。密钥不写入源码、文档或测试记录。

| 位置 | 用途 |
| --- | --- |
| `app/config.py` | 配置定义与默认值 |
| `.env` | 当前机器的本地配置，已加入忽略规则 |
| `models/bge-m3/` | 包内 BGE-M3 模型 |
| `paddle_cache/official_models/` | 包内 OCR 模型 |
| `data/` | 首次运行后生成的账号、保单、解析结果及向量库 |
| `test_data/` | 固定测试样本与回归基准 |

业务数据默认位于 `backend/data/`。可通过 `DATA_DIR` 改到独立持久化目录；`UPLOADS_DIR`、`PARSED_DIR`、`SUMMARIES_DIR`、`VECTOR_STORE_DIR` 等可单独覆盖。运行和测试时不要将个人保单放进固定测试样本目录。

本地开发可启用 `APP_ENV=development`、`AUTH_MOCK_ENABLED=true` 使用测试账号；生产环境禁用测试登录。保单及雷达接口需要有效登录，具体请求与响应以实时 `/docs` 为准，交接时的接口快照见 [`../docs/api/openapi.json`](../docs/api/openapi.json)。

## 代码与资料结构

```text
backend/
├── app/
│   ├── api/              # HTTP 路由与账号校验
│   ├── schemas/          # 请求、响应和内部数据结构
│   ├── services/         # 保单、摘要、问答、理赔和雷达业务编排
│   ├── parsers/          # PDF 解析
│   ├── ocr/              # OCR 引擎
│   ├── chunking/         # 文本分块
│   ├── embeddings/       # 向量与混合特征
│   ├── retrieval/        # 检索
│   ├── reranking/        # 重排实现
│   ├── vector_store/     # 向量库适配
│   ├── evidence/         # 证据包
│   ├── llm/              # 模型服务适配
│   ├── config.py         # 应用配置
│   └── main.py           # FastAPI 入口
├── scripts/              # 后端专用导入、评测与运维脚本
├── tests/                # 自动化测试
├── test_data/            # 测试样本、雷达离线夹具、回归基准
├── models/               # 本地模型
├── paddle_cache/         # OCR 模型
├── run_backend.py        # Mac 后端启动入口
├── requirements.txt      # 通用运行依赖
├── requirements-dev.txt  # 测试依赖
└── requirements-macos.in # Mac 依赖输入；交接锁定位于 runtime/locks/
```

新增后端说明放入 `../docs/backend/` 并更新该目录索引。通用启动工具放入项目根的 `scripts/`；仅用于后端的工具放入本目录 `scripts/`。保留固定样本和历史结果的来源及版本信息。

## 测试

项目使用 `pytest`，配置见 `pytest.ini`。测试依赖清单为 `requirements-dev.txt`；包内 Mac 运行环境不保证包含全部开发工具，运行前先确认当前解释器已具备所选测试依赖。

完成环境准备后，在 `backend/` 目录用对应解释器运行，例如：

```bash
cd backend
../.local/current/bin/python3 -m pytest -p no:cacheprovider tests/test_radar_scan.py::test_packaged_offline_cli_runs_without_paid_services
```

这个既有测试将数据写入 pytest 临时目录，使用假模型和假检索，验证雷达样本导入、测试账号准备、扫描缓存和结果导出，适合检查目录调整后的离线路径。更完整的雷达验收流程见 [`../docs/backend/radar_testing.md`](../docs/backend/radar_testing.md)。

需要真实模型或外部服务的测试带有独立开关（如 `KDBD_OCR_SMOKE`、`KDBD_HYBRID_EMBEDDING_SMOKE`、`KDBD_DEEPSEEK_SMOKE`），运行前按测试源码确认资源、数据目录和外部调用范围。历史交接测试数字不代表当前机器已完成同样的验证，原始说明保存在 [`../docs/archive/handoff-20261109/backend-README.md`](../docs/archive/handoff-20261109/backend-README.md)。
