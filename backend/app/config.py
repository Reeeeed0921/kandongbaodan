"""应用配置，从环境变量或项目根目录的 .env 读取。"""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（app/ 的上一级）
BASE_DIR = Path(__file__).resolve().parent.parent


def _load_local_environment() -> None:
    """Use one local configuration source for Settings and getenv clients.

    The process environment keeps priority over .env, including an explicitly
    empty value, so deployments can deliberately disable an external service.
    """
    load_dotenv(BASE_DIR / ".env", override=False)


_load_local_environment()


class Settings(BaseSettings):
    """全局配置。敏感信息只从环境变量/.env 读取，不写死在代码里。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "看懂保单"
    # development | production。生产部署必须设置 APP_ENV=production。
    app_env: str = "development"
    # Development-only test account. Never enabled by default or in production.
    auth_mock_enabled: bool = False
    # Uploads are stored first; paid analysis is authorized by the server ledger.
    analysis_payment_required: bool = True
    membership_required: bool = True
    # Explicit local testing only; never grants membership or production access.
    radar_local_preview_enabled: bool = False
    # Comma-separated browser origins for production (for example,
    # https://app.example.com). Development additionally permits local ports.
    cors_allow_origins: str = ""

    # Durable rate limits; daily budgets reset at midnight Asia/Shanghai.
    sms_daily_limit: int = Field(default=100, ge=0)
    sms_ip_ten_minute_limit: int = Field(default=5, ge=1)
    sms_ip_daily_limit: int = Field(default=20, ge=1)
    site_ip_minute_limit: int = Field(default=120, ge=1)
    upload_ip_minute_limit: int = Field(default=6, ge=1)
    upload_user_daily_limit: int = Field(default=20, ge=1)
    upload_user_daily_files: int = Field(default=100, ge=1)
    upload_batch_max_files: int = Field(default=9, ge=1, le=9)

    # Resource admission and operational disk warnings.
    processing_max_concurrent: int = Field(default=4, ge=1, le=16)
    pdf_max_pages: int = Field(default=80, ge=1, le=5000)
    disk_warning_used_percent: float = Field(default=80, gt=0, lt=100)
    disk_critical_used_percent: float = Field(default=90, gt=0, le=100)
    disk_min_free_mb: int = Field(default=1024, ge=1)
    disk_check_interval_seconds: int = Field(default=60, ge=5)
    disk_alert_repeat_seconds: int = Field(default=1800, ge=60)
    disk_alert_email_to: str = ''
    smtp_host: str = ''
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_security: str = 'ssl'
    smtp_username: str = ''
    smtp_password: SecretStr = SecretStr('')
    smtp_from: str = ''

    # ---------- 服务监听（Phase 10A） ----------
    # 生产由 systemd / 容器注入。默认仅本机回环，避免误暴露到公网。
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # ---------- 数据根目录（Phase 10A） ----------
    # 生产应指向 Git repo 之外的持久化路径，例如 /var/lib/kandongbaodan。
    # 开发默认沿用仓库内 data/，与 Phase 9 行为一致。
    data_dir: Path = BASE_DIR / "data"

    # ---------- LLM / Answer Generation（Phase 8B） ----------
    # provider 决定使用哪种生成实现：
    #   "deepseek" → DeepSeek（OpenAI 兼容 API，真实调用）
    #   "fake"     → 测试 / 演示用确定性桩（不联网、不加载模型）
    # 上层 answer service 只依赖 AnswerGenerator 抽象，切换 provider 只改这里。
    llm_provider: str = "deepseek"
    deepseek_base_url: str = "https://api.deepseek.com"
    # 保留既有默认值以兼容未提供 .env 的部署；DEEPSEEK_MODEL 可覆盖它。
    deepseek_model: str = "deepseek-v4-pro"
    # Radar upstream tools reuse DEEPSEEK_API_KEY unless separately configured.
    deepseek_search_api_key: SecretStr | None = None
    deepseek_fetch_api_key: SecretStr | None = None
    deepseek_search_endpoint: str = "https://api.deepseek.com/v1/tools/search"
    deepseek_fetch_endpoint: str = "https://api.deepseek.com/v1/tools/fetch"
    radar_upstream_timeout_s: float = Field(default=30.0, gt=0, le=120)
    radar_upstream_max_content_chars: int = Field(default=40000, ge=1000, le=100000)
    # API Key 由运行环境或本地、被 Git 忽略的 .env 提供；不写死在代码或日志。
    # 已导出的 DEEPSEEK_API_KEY 优先。缺失或为空时客户端构造会 fail fast。

    # 上传 PDF 的体积上限（MB），唯一来源，其他位置一律从这里换算
    max_upload_size_mb: int = 30

    # ---------- Phase 10A 行为开关 ----------
    # 上传后是否自动在后台跑 ingestion（parse→chunk→index）。
    # 生产=true；测试=false（测试不跑真实重活，避免污染真实 data 目录）。
    auto_ingest_on_upload: bool = True
    # /ask 是否强制要求 policy 状态为 ready（否则 409）。
    # 生产=true；测试=false（旧测试直接对已索引 policy 提问）。
    require_ready_for_ask: bool = True

    # 保单原始文件存放根目录（未显式设置时由 data_dir 派生）
    uploads_dir: Path | None = None

    # 解析结果存放根目录（未显式设置时由 data_dir 派生）
    parsed_dir: Path | None = None

    # 保单体检 summary 缓存根目录（未显式设置时由 data_dir 派生；Phase 9.8）
    summaries_dir: Path | None = None

    # OCR 判定阈值：全文字符数低于该值，判定需要 OCR
    pdf_min_text_characters: int = 200

    # OCR 判定阈值：有文本的页数占比低于该值，判定需要 OCR
    pdf_min_text_page_ratio: float = 0.5

    # OCR 兜底开关：关闭后解析服务只使用 PDF 原生文本层
    ocr_enabled: bool = True

    # OCR 引擎类型：当前仅支持 paddle（PaddleOCR）。缺包或关闭时自动回退原生层
    ocr_engine: str = "paddle"

    # 扫描页栅格化清晰度（DPI），用于把 PDF 页面渲染成图像再交给 OCR
    ocr_dpi: int = 200

    # 分块（Chunking）参数：deterministic character-based，第一版不做语义分块。
    # chunk_size 为每个块的最大字符数，chunk_overlap 为相邻块重叠字符数（须 < chunk_size）。
    chunk_size: int = 800
    chunk_overlap: int = 120

    # ---------- Embedding ----------
    # 第一版固定 BAAI/bge-m3（中文/multilingual dense，dim=1024，支持长文本）。
    # 后续可扩展 sparse / hybrid，但本阶段只使用 dense。
    embedding_model_name: str = "BAAI/bge-m3"
    embedding_dimension: int = 1024
    # embedding 批大小：Mac Apple Silicon 上的合理默认值，硬件相关数值集中此处。
    embedding_batch_size: int = 16

    # ---------- Milvus（本地开发用 Milvus Lite，单文件数据库） ----------
    # 数据库文件位于 data/vector_store/（已在 .gitignore 忽略），不要提交 .db。
    # 未显式设置时由 data_dir 派生（生产指向 /var/lib/kandongbaodan/vector_store）
    vector_store_dir: Path | None = None
    # 默认本地文件 URI；未来迁移 Standalone 时改为 http://localhost:19530，业务代码无需重写。
    milvus_uri: str | None = None
    milvus_collection_name: str = "policy_chunks"
    # Phase 7A+ hybrid（dense+sparse）使用独立 DB 文件与 collection，避免与 Phase 6 混淆。
    milvus_hybrid_uri: str | None = None
    milvus_hybrid_collection_name: str = "policy_chunks_hybrid"
    # 相似度度量：第一版固定 COSINE（higher = more similar）。不要同时尝试 L2/IP。
    milvus_metric_type: str = "COSINE"

    # ---------- Retrieval ----------
    retrieval_default_top_k: int = 5

    # ---------- Reranker（Cross-Encoder，可插拔 provider） ----------
    # provider 决定使用哪种重排实现：
    #   "local_bge"    → 本地 BAAI/bge-reranker-v2-m3（离线 baseline；2.6GB，延迟瓶颈）
    #   "siliconflow"  → SiliconFlow 云端 /v1/rerank（同模型；Phase 9.6 生产默认）
    #   "cloud"        → 预留接口占位（未实现外部 API）
    # 上层 retrieval pipeline 只依赖 Reranker 抽象，切换 provider 只改这里。
    #
    # Phase 9.6 benchmark（18 题）结论：云端 P95 1.259s / 0 超时 / 0 fallback，
    # Hit@5=0.944 与 Dense 持平且 Recall@5 更优（0.898 vs 0.870），
    # 因此生产默认切到 siliconflow。local_bge 保留为离线 baseline，
    # 生产启动不再加载其 2.6GB 模型（本地实现本身是惰性加载）。
    reranker_provider: str = "siliconflow"
    # ---------- SiliconFlow Cloud Reranker（Phase 9.6） ----------
    # provider="siliconflow" 时生效。API Key 只从环境变量 SILICONFLOW_API_KEY 读取，
    # 不在 config / 代码 / 日志 / Git 中保存任何密钥值。
    siliconflow_rerank_endpoint: str = "https://api.siliconflow.cn/v1/rerank"
    siliconflow_rerank_model: str = "BAAI/bge-reranker-v2-m3"
    # 连接/读取超时（秒）。云端目标是替代本地 2.6GB 模型的 >180s 延迟瓶颈。
    siliconflow_connect_timeout_s: float = 5.0
    siliconflow_read_timeout_s: float = 20.0
    reranker_model_name: str = "BAAI/bge-reranker-v2-m3"
    # Apple Silicon 优先稳定：不使用 MPS/fp16（避免数值不稳定 / SIGABRT）。
    reranker_device: str = "cpu"
    reranker_use_fp16: bool = False
    # Candidate 数量（进入 reranker 的候选上限，必须 > final_k，本阶段固定 10）。
    reranker_candidate_k: int = 10
    # Reranker 输出的最终条数（本阶段固定 5）。
    reranker_final_k: int = 5

    # ---------- RAG Evidence Pack（Phase 8A） ----------
    # 交给后续生成层的证据上限：最多取 rerank 后的前 N 条（按 rerank_rank）。
    rag_max_evidence_items: int = 5
    # 证据上下文字符预算：按 rerank 顺序累加，到达上限后停止追加；
    # 若仅剩的一条证据超过剩余预算，则截断该条并标记 truncated=True。
    rag_max_context_characters: int = 10000
    # overlap 去重阈值：相邻证据文本首尾重叠 >= 该字符数时，裁掉后一条开头的重复区域。
    rag_overlap_trim_threshold: int = 40

    def model_post_init(self, __context) -> None:  # noqa: D105
        """把未显式设置的目录/URI 从 data_dir 派生。

        这样生产只需设一个 DATA_DIR（如 /var/lib/kandongbaodan）即可整体迁移，
        也可单独用 UPLOADS_DIR / PARSED_DIR / VECTOR_STORE_DIR / MILVUS_* 覆盖。
        开发未设置任何环境变量时仍等价于仓库内 data/，与 Phase 9 行为一致。
        """
        if self.disk_warning_used_percent >= self.disk_critical_used_percent:
            raise ValueError('Disk warning threshold must be below critical threshold')
        if self.smtp_security not in ('ssl', 'starttls'):
            raise ValueError('SMTP_SECURITY must be ssl or starttls')
        if self.uploads_dir is None:
            self.uploads_dir = self.data_dir / "uploads"
        if self.parsed_dir is None:
            self.parsed_dir = self.data_dir / "parsed"
        if self.summaries_dir is None:
            self.summaries_dir = self.data_dir / "summaries"
        if self.vector_store_dir is None:
            self.vector_store_dir = self.data_dir / "vector_store"
        if self.milvus_uri is None:
            self.milvus_uri = str(self.vector_store_dir / "kandongbaodan.db")
        if self.milvus_hybrid_uri is None:
            self.milvus_hybrid_uri = str(self.vector_store_dir / "kandongbaodan_hybrid.db")

    @property
    def max_upload_bytes(self) -> int:
        """体积上限换算为字节数。"""
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def deepseek_api_key(self) -> str | None:
        """读取 DEEPSEEK_API_KEY；本地 .env 在模块加载时可补入进程环境。

        不在 Settings 中保存密钥；缺失时返回 None，由 DeepSeekAnswerGenerator 负责
        fail-fast（抛出 RuntimeError：DEEPSEEK_API_KEY is not configured）。
        """
        return os.getenv("DEEPSEEK_API_KEY")


@lru_cache
def get_settings() -> Settings:
    """获取配置单例。"""
    return Settings()


settings: Settings = get_settings()
