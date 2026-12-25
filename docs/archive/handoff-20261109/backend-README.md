# 看懂保单 Backend

「看懂保单」iOS App 的 Python 后端服务，基于 FastAPI。

## 架构

```
iOS App
   ↓ HTTP API
FastAPI
├── OCR        # 保单识别（后续实现）
├── RAG        # 条款检索增强（后续实现）
├── Database   # 数据持久化（后续实现）
└── LLM        # 大模型问答（后续实现）
```

## 环境要求

- Python 3.11
- Conda 环境名称固定为 `kandongbaodan`

本项目**统一使用 Conda 环境 `kandongbaodan`**，不使用 `.venv` / `venv` / `virtualenv`。
所有 `pip install`、`pytest`、`uvicorn`、Python 脚本、OCR、RAG、Embedding、数据库与 LLM SDK
均在该环境中运行。

## 本地启动

### 1. 创建环境并安装依赖

```bash
conda create -n kandongbaodan python=3.11 -y
conda activate kandongbaodan
pip install -r requirements-dev.txt
```

> 环境若已存在，直接 `conda activate kandongbaodan` 即可，不要重复创建。
> 安装任何新包前，请先确认终端前缀为 `(kandongbaodan)`。

### 2. 配置环境变量

```bash
cp .env.example .env
```

按需填写 `.env` 中的配置，`.env` 不会提交到 Git，也不要把密钥写进代码。

### 3. 启动服务

```bash
conda activate kandongbaodan

python -m uvicorn app.main:app \
  --reload \
  --host 127.0.0.1 \
  --port 8000
```

启动后访问：

- `GET /` → `{"message": "看懂保单后端运行正常"}`
- `GET /health` → `{"status": "ok"}`
- `GET /api/v1/health` → `{"status": "ok"}`
- 交互式文档：<http://127.0.0.1:8000/docs>

## 当前接口

### 账号与保单归属

- `POST /api/v1/auth/sms/request`：请求手机号验证码。尚未配置真实短信供应商时返回 `503`，不会在响应或日志中暴露验证码。
- `POST /api/v1/auth/sms/verify`：用一次性验证码登录，返回 Bearer token 和 `{id, phone}`。
- `GET /api/v1/auth/me`、`POST /api/v1/auth/logout`：查询当前账号、撤销会话。
- 开发阶段可设置 `APP_ENV=development` 和 `AUTH_MOCK_ENABLED=true`，再调用 `POST /api/v1/auth/mock-login` 使用独立测试账号。生产环境始终禁用此接口，且禁用后已有测试会话也会失效。

全部保单接口需携带 `Authorization: Bearer <token>`。保单归属保存在 `DATA_DIR/auth.sqlite3`；旧版无归属保单不会自动分配给登录用户，迁移时需明确核实所属账号。

### POST /api/v1/policies/upload

上传 PDF 保单。仅接受 `.pdf`，单个文件不超过 `MAX_UPLOAD_SIZE_MB`（默认 30 MB）。

```bash
curl -X POST http://127.0.0.1:8000/api/v1/policies/upload \
  -F "file=@保单.pdf;type=application/pdf"
```

```json
{
  "policy_id": "550e8400-e29b-41d4-a716-446655440000",
  "original_filename": "保单.pdf",
  "content_type": "application/pdf",
  "size_bytes": 123456,
  "status": "uploaded"
}
```

错误响应：`400` 文件名/扩展名/Content-Type 不合法、文件头不是 `%PDF-` 或文件为空，`413` 超过体积上限。

文件落盘位置（原始文件名只作为 metadata，磁盘统一命名 `original.pdf`）：

```
data/uploads/<policy_id>/original.pdf
```

### POST /api/v1/policies/{policy_id}/parse

解析 PDF 原生文本层，写出 `parsed.json`。本阶段**不执行 OCR**。

```bash
curl -X POST http://127.0.0.1:8000/api/v1/policies/<policy_id>/parse
```

```json
{
  "policy_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "parsed",
  "page_count": 20,
  "total_characters": 15234,
  "needs_ocr": false
}
```

扫描件同样返回解析成功，仅以 `needs_ocr: true` 标记需要后续 OCR 兜底。
保单不存在返回 `404`，PDF 损坏返回 `400`。

解析结果：

```
data/parsed/<policy_id>/parsed.json
```

结构（页码从 1 开始并全程保留，供后续 RAG 引用「依据合同第 N 页」）：

```json
{
  "policy_id": "...",
  "source_file": "original.pdf",
  "page_count": 2,
  "total_characters": 370,
  "needs_ocr": false,
  "pages": [
    { "page_number": 1, "text": "...", "character_count": 183, "has_text": true }
  ]
}
```

### GET /api/v1/policies/{policy_id}

查询保单状态，不存在返回 `404`。

```json
{ "policy_id": "550e8400-...", "status": "parsed" }
```

当前状态取值：

| 状态 | 含义 |
|---|---|
| `uploaded` | 已上传，尚未解析 |
| `parsed` | 已解析，原生文本充足 |
| `needs_ocr` | 已解析，原生文本不足，需要 OCR 兜底 |

状态体系后续再扩展：`indexed / ready / failed`。

## 运行测试

```bash
conda activate kandongbaodan
pytest
```

测试依赖（含 `pytest`、`httpx`）统一维护在 `requirements-dev.txt` 中，
生产依赖维护在 `requirements.txt` 中。
新增生产依赖请同步更新 `requirements.txt`，新增开发/测试依赖请同步更新 `requirements-dev.txt`。

## 目录结构

```
kandongbaodan_backend/
├── app/
│   ├── api/         # 路由层（统一出口 app/api/router.py）
│   ├── database/    # 数据库连接
│   ├── models/      # 数据模型
│   ├── ocr/         # OCR 解析
│   ├── rag/         # RAG 检索
│   ├── schemas/     # Pydantic 请求/响应模型
│   ├── config.py    # 环境变量配置
│   └── main.py      # FastAPI 应用入口
├── data/
│   ├── uploads/     # 上传的保单原件
│   ├── parsed/      # 解析结果
│   └── vector_store/# 向量库
└── tests/           # 测试用例
```

## 当前阶段

第一阶段：规范、可运行、可测试的 FastAPI 基础工程。

当前已接入保单处理与账号隔离；真实短信供应商尚未接入。
