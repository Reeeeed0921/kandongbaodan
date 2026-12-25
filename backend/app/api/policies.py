"""保单相关接口。

    POST /api/v1/policies/upload            上传 PDF 保单
    POST /api/v1/policies/{policy_id}/parse 解析 PDF 原生文本（含 OCR 兜底）
    POST /api/v1/policies/{policy_id}/chunk 对 parsed.json 做确定性分块
    GET  /api/v1/policies/{policy_id}       查询保单状态

本模块只做三件事：请求校验、调用 service、构造响应。
文件系统与解析逻辑分别在 app/services/ 与 app/parsers/ 中。
"""

from __future__ import annotations

import re
import json
import logging
import os
import sqlite3
import shutil
import threading
import uuid
from pathlib import Path, PurePosixPath

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse, Response
from app.services.pdf_page_image import render_original_page, PageImageError
from app.services.pdf_layout import get_pdf_layout
from app.services.table_projection import table_pages, text_and_tables

from app.api.auth import get_auth_store, get_current_user, require_policy_owner
from app.api import payments as payment_api
from app.payments.gateway import PaymentError, checkout_channel
from app.payments.membership_store import MembershipAnalysisAvailable
from pydantic import BaseModel, ConfigDict, Field
from app.services.auth_store import AuthStore, AuthUser
from app.services.processing_slots import processing_slot, reserve_processing, is_resource_processing, document_lock
from app.services.disk_monitor import require_disk_space
from app.services.pdf_limits import check_pdf_pages, PdfPageLimitError
from app.schemas.answer import AskRequest, PolicyAskResponse
from app.services.exchange_evidence_display import enrich_exchange_evidence
from app.schemas.policy_history import PolicyHistoryPage
from app.services.policy_history import HistoryPolicyNotFound, PolicyHistoryStore
from app.schemas.policy import (
    InsuredPersonInfo,
    STATUS_CHUNKED,
    STATUS_INDEXED,
    STATUS_NEEDS_OCR,
    STATUS_PARSED,
    STATUS_UPLOADED,
    PolicyChunkResponse,
    PolicyBatchUploadResponse,
    PolicyIndexResponse,
    PolicyParseResponse,
    PolicyRerankResponse,
    PolicySearchResponse,
    PolicyStatusResponse,
    PolicyUploadResponse,
    SearchRequest,
)
from app.services.document_indexer import (
    DocumentIndexerError,
    DocumentIndexerService,
    HybridDocumentIndexerService,
)
from app.retrieval.retriever import HybridRetriever, Retriever
from app.services.retrieval_pipeline import (
    RetrievalPipeline,
    build_retrieval_pipeline,
)
from app.config import settings
from app.ocr.ocr_engine import build_ocr_engine
from app.services.document_chunker import DocumentChunkError, DocumentChunkerService
from app.services.document_parser import DocumentParseError, DocumentParserService
from app.services.policy_storage import PolicyStorage, PolicyStorageError
from app.services.policy_list_info import policy_list_summary_info
from app.services.evidence_display import enrich_summary_evidence
from app.llm.factory import build_answer_generator
from app.llm.base import AnswerGenerator, RAGGenerationError
from app.services.rag_pipeline import RAGPipeline, build_rag_pipeline
from app.vector_store.milvus_store import HybridMilvusStore
from app.services.policy_ingestion import (
    PolicyIngestionService,
    read_status as read_ingest_status,
    write_status as write_ingest_status,
    STATUS_FAILED as INGEST_FAILED,
    STATUS_PROCESSING as INGEST_PROCESSING,
    STATUS_READY as INGEST_READY,
    STATUS_UPLOADED as INGEST_UPLOADED,
)
from app.schemas.claim import (
    MAX_CLAIM_LENGTH,
    ClaimVerificationRequest,
    ClaimVerificationResponse,
)
from app.llm.claim_base import ClaimVerificationError
from app.services.claim_pipeline import (
    ClaimVerificationPipeline,
    build_claim_verification_pipeline,
)
from app.llm.summary_base import SummaryGenerationError
from app.schemas.summary import PolicySummaryResponse
from app.services.summary_pipeline import (
    SummaryCacheStore,
    SummaryPipeline,
    SummaryRetrievalError,
    build_summary_pipeline,
)

router = APIRouter(
    prefix="/policies", tags=["policies"], dependencies=[Depends(get_current_user)]
)
# FastAPI BackgroundTasks run in this process. Register before sending the
# upload/retry response, so polling and deletion can distinguish live work from
# a processing status left on disk by a previous process.
_lifecycle_lock = threading.RLock()
_active_ingestions: set[str] = set()

# 允许的 Content-Type：application/pdf 为标准值，
# octet-stream 用于兼容部分客户端未正确设置的情况。
ALLOWED_CONTENT_TYPES = {"application/pdf", "application/octet-stream"}
_BATCH_CONTENT_TYPES = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".jpg": {"image/jpeg", "application/octet-stream"},
    ".jpeg": {"image/jpeg", "application/octet-stream"},
    ".png": {"image/png", "application/octet-stream"},
    ".webp": {"image/webp", "application/octet-stream"},
}


def get_storage() -> PolicyStorage:
    """存储服务依赖，便于测试时替换 base_dir。"""
    return PolicyStorage()


def _analysis_needs_payment(policy_id: str, storage: PolicyStorage) -> bool:
    if not settings.analysis_payment_required:
        return False
    # Only existing, completed pre-paywall policies retain their previous access.
    try:
        metadata = json.loads((storage.policy_dir(policy_id) / "metadata.json").read_text(encoding="utf-8"))
        marked = metadata.get("analysis_payment_required") is True
    except (OSError, ValueError, AttributeError):
        marked = False
    return marked or read_ingest_status(policy_id).get("status") != INGEST_READY


def _analysis_payment(policy_id: str, user: AuthUser, storage: PolicyStorage, *, start=False) -> dict:
    required = _analysis_needs_payment(policy_id, storage)
    result = {"policy_id": policy_id, "payment_required": required, "paid": False,
              "available": False, "environment": None,
              "sku": os.getenv("ALIPAY_ANALYSIS_SKU", "policy_analysis"),
              "subject": "保单分析", "amount": None, "order": None, "message": None,
              "membership_remaining": 0}
    if not required:
        result["available"] = True
        return result
    try:
        service = payment_api._service()
        result["environment"] = service.config.environment
        # Authorization survives a price/catalog change and failed analysis.
        paid = service.store.analysis_authorized(user.id, policy_id, service.config.app_id,
                                                  service.config.environment, start=start)
        result["paid"] = paid
        member = service.store.membership_state(user.id, service.config.app_id, service.config.environment)
        result["membership_remaining"] = member["analysis_remaining"]
        access = service.store.analysis_access(user.id, policy_id, service.config.app_id, service.config.environment)
        result["payment_required"] = not access
        order = (service.store.authorized_analysis_order(user.id, policy_id, service.config.app_id, service.config.environment)
                 if paid else service.store.analysis_order(user.id, policy_id, service.config.app_id,
                                                           service.config.environment, service.analysis_sku()))
        if order:
            result["order"] = payment_api.public_order(order)
        product = service.analysis_product()
        result.update(product)
        result["available"] = True
    except (PaymentError, sqlite3.Error):
        result["message"] = "保单分析收款暂未就绪，请稍后再试"
    return result


def require_analysis_payment(policy_id: str, user: AuthUser = Depends(require_policy_owner),
                             storage: PolicyStorage = Depends(get_storage)) -> AuthUser:
    if not settings.analysis_payment_required:
        return user
    if not storage.exists(policy_id):
        raise HTTPException(404, "保单不存在")
    state = _analysis_payment(policy_id, user, storage)
    if state["payment_required"]:
        raise HTTPException(402, detail={"message": state["message"] or "请先为这份保单付款，再开始分析",
                                         "policy_id": policy_id, "payment_required": True})
    return user


def _check_processing_resources(policy_id: str, storage=None):
    if storage is not None:
        if not storage.exists(policy_id):
            raise HTTPException(404, '保单不存在')
        try:
            check_pdf_pages(storage.policy_dir(policy_id) / 'original.pdf', allow_unreadable=True)
        except PdfPageLimitError as exc:
            raise HTTPException(413, str(exc)) from exc
    for path in (settings.data_dir, settings.parsed_dir, settings.vector_store_dir, settings.summaries_dir):
        require_disk_space(path, reserve_bytes=settings.max_upload_bytes * 2)


def require_processing_slot(policy_id: str, user: AuthUser = Depends(get_current_user),
                            storage: PolicyStorage = Depends(get_storage)):
    with processing_slot(user.id, policy_id):
        _check_processing_resources(policy_id, storage)
        yield


def _mark_analysis_started(policy_id: str, user: AuthUser, storage: PolicyStorage) -> None:
    # Called only when a validated operation is actually about to execute.
    if not _analysis_needs_payment(policy_id, storage):
        return
    try:
        service = payment_api._service()
        allowed = service.store.analysis_access(user.id, policy_id, service.config.app_id,
                                               service.config.environment, consume=True)
    except (PaymentError, sqlite3.Error):
        allowed = False
    if not allowed:
        raise HTTPException(402, "保单分析付款尚未确认或已退款")


class AnalysisOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")


@router.get("/{policy_id}/analysis-payment")
def analysis_payment_status(policy_id: str, user: AuthUser = Depends(require_policy_owner),
                            storage: PolicyStorage = Depends(get_storage)):
    if not storage.exists(policy_id):
        raise HTTPException(404, "保单不存在")
    return _analysis_payment(policy_id, user, storage)


@router.post("/{policy_id}/analysis-payment")
def create_analysis_payment(policy_id: str, body: AnalysisOrderRequest, response: Response, request: Request,
                            user: AuthUser = Depends(require_policy_owner),
                            storage: PolicyStorage = Depends(get_storage)):
    if not storage.exists(policy_id):
        raise HTTPException(404, "保单不存在")
    stage = 'load_config'
    logging.getLogger(__name__).warning('payment_attempt kind=analysis')
    try:
        service = payment_api._service()
        stage = 'create_order'
        if service.store.analysis_authorized(user.id, policy_id, service.config.app_id, service.config.environment):
            order = service.store.authorized_analysis_order(user.id, policy_id, service.config.app_id,
                                                            service.config.environment)
            return {"order": payment_api.public_order(order), "payment_html": None}
        order, token = service.create(user.id, service.analysis_sku(), body.idempotency_key, policy_id=policy_id,
                                      checkout_channel=checkout_channel(request.headers.get('user-agent', '')))
        stage = 'build_form'
        form = None if order["status"] in {"PAID", "CLOSED"} else service.gateway.page_pay(order)
        payment_api.set_order_cookie(response, token, service)
        return {"order": payment_api.public_order(order), "payment_html": form}
    except MembershipAnalysisAvailable as exc:
        raise HTTPException(409, str(exc)) from None
    except PaymentError as exc:
        logging.getLogger(__name__).warning('payment_attempt_failed kind=analysis stage=%s', stage)
        raise HTTPException(503, str(exc)) from None


def get_policy_history_store(auth_store: AuthStore = Depends(get_auth_store)) -> PolicyHistoryStore:
    try:
        return PolicyHistoryStore(auth_store.path)
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="问答记录服务暂不可用，请稍后重试") from exc


def _save_policy_exchange(
    policy_id: str, user: AuthUser, history: PolicyHistoryStore,
    response: PolicyAskResponse | ClaimVerificationResponse,
) -> None:
    if response.policy_id != policy_id:
        raise HTTPException(status_code=502, detail="回答与保单不匹配，请稍后重试")
    try:
        history.save(user.id, response)
    except HistoryPolicyNotFound:
        raise HTTPException(status_code=404, detail="保单不存在") from None
    except sqlite3.Error as exc:
        raise HTTPException(status_code=503, detail="回答已生成，但记录保存失败，请稍后重试") from exc


def get_parser_service() -> DocumentParserService:
    """解析服务依赖，便于测试时替换目录。

    按配置构建 OCR 引擎并注入；若 OCR 关闭或引擎不可用，自动回退原生文本层。
    """
    ocr_engine = build_ocr_engine(enabled=settings.ocr_enabled, kind=settings.ocr_engine)
    return DocumentParserService(ocr_engine=ocr_engine)


def get_read_parser_service() -> DocumentParserService:
    """Read existing parsed data without loading an OCR engine."""
    return DocumentParserService(ocr_engine=None)


def get_chunker_service() -> DocumentChunkerService:
    """分块服务依赖，便于测试时替换目录与分块参数。"""
    return DocumentChunkerService()


def get_indexer() -> DocumentIndexerService:
    """索引服务依赖（Phase 7A：默认走 hybrid 索引，写 `policy_chunks_hybrid`）。

    内部惰性构建 hybrid Embedding 引擎与 Milvus 连接；真实 BGE-M3 仅在索引时被加载。
    """
    return HybridDocumentIndexerService()


def get_retriever() -> Retriever:
    """检索编排依赖（Phase 7A：默认走 HybridRetriever，支持 dense/sparse/hybrid）。

    - 默认 pytest 不触发真实模型加载（引擎惰性；只有 /index、/search 调用才加载）。
    - 真实 BGE-M3 仅在 KDBD_HYBRID_EMBEDDING_SMOKE=1 或真实请求路径下加载。
    - mode 默认 "dense" 以保持 Phase 6 API 向后兼容。
    """
    from app.embeddings.hybrid_embedding_engine import build_hybrid_embedding_engine
    from app.vector_store.milvus_store import HybridMilvusStore

    return HybridRetriever(
        embedding_engine=build_hybrid_embedding_engine(),
        milvus_store=HybridMilvusStore(),
    )


def get_reranker_pipeline() -> RetrievalPipeline:
    """重排检索 pipeline 依赖（Phase 7B）。

    构建 HybridRetriever + 由 config.reranker_provider 决定的 Reranker。
    本地 BGE Reranker 惰性加载（构造不触发模型下载/初始化），默认 pytest 不加载模型。
    """
    return build_retrieval_pipeline()


def get_answer_generator() -> AnswerGenerator:
    """生成器依赖（Phase 8B）。

    默认由 settings.llm_provider 决定（"deepseek" 真实 / "fake" 桩）。
    默认 pytest 通过 dependency_overrides 替换为 FakeAnswerGenerator，
    不触发真实 LLM 调用 / API Key 校验。
    """
    return build_answer_generator()


def get_rag_pipeline() -> RAGPipeline:
    """RAG Pipeline 依赖（Phase 8C）。

    组合 RetrievalPipeline（hybrid 检索 + Reranker）+ EvidenceBuilder + AnswerGenerator（可插拔）。
    默认惰性，不加载模型 / 不联网，直到真实请求路径才触发。
    """
    return build_rag_pipeline()


# 合法 policy_id：UUID 或测试保单（如 pingan_1810）。仅允许字母/数字/下划线/连字符，
# 排除 `.` `/` `\` 等路径穿越字符，长度上限 128。
_POLICY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _validate_policy_id(policy_id: str) -> None:
    """校验 policy_id 是安全标识（UUID 或如 pingan_1810 的测试保单），防止路径穿越。"""
    if not _POLICY_ID_RE.match(policy_id):
        raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")


def _require_ready_policy(policy_id: str, storage: PolicyStorage) -> None:
    """统一 existence + readiness 语义（供 /ask 与 /verify-claim 复用，不重复逻辑）。

    - policy 不存在 → 404（以磁盘 original.pdf 为准：复用 PolicyStorage.exists，
      不猜 status 文件、不靠 Milvus/retrieval 报错）
    - policy 存在但未 ready（且 require_ready_for_ask 开启）→ 409
    - 其余放行，由调用方继续执行
    """
    if not storage.exists(policy_id):
        raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")
    if settings.require_ready_for_ask:
        st = read_ingest_status(policy_id)
        if st.get("status") != INGEST_READY:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Policy is not ready for questions.",
                    "policy_id": policy_id,
                    "status": st.get("status"),
                    "stage": st.get("stage"),
                },
            )


def _public_ingestion_status(state: dict) -> dict:
    """Expose lifecycle progress without leaking internal exception details."""
    return {
        "status": state.get("status"),
        "stage": state.get("stage"),
        "error": (
            "部分页面未能识别，请检查图片清晰度并重试，或补充清晰的文件"
            if state.get("error") == "[parse] source_pages_incomplete"
            else "保单处理失败，请重试" if state.get("error") else None
        ),
    }


def _effective_ingestion_status(policy_id: str) -> dict:
    """Recover an interrupted processing job on first read after restart.

    Call while holding _lifecycle_lock so registration and recovery cannot race.
    Kernel locks also recognize tasks running in a different worker.
    """
    state = read_ingest_status(policy_id)
    if (state.get("status") == INGEST_PROCESSING and policy_id not in _active_ingestions
            and not is_resource_processing(policy_id)):
        return write_ingest_status(
            policy_id,
            INGEST_FAILED,
            state.get("stage"),
            "处理任务已中断，请重试",
        )
    return state


def _scheduled_ingestion(policy_id: str, authorization=None, reservation=None) -> None:
    try:
        if authorization is not None:
            user, auth_store, storage = authorization
            if not storage.exists(policy_id) or not auth_store.owns_policy(policy_id, user.id):
                raise HTTPException(404, "保单不存在")
            _mark_analysis_started(policy_id, user, storage)
        elif settings.analysis_payment_required:
            raise HTTPException(402, "保单分析需要已验证的付款授权")
        _run_ingestion(policy_id)
    except HTTPException:
        write_ingest_status(policy_id, INGEST_FAILED, "payment", "分析开始前未通过付款或归属核验")
    finally:
        with _lifecycle_lock:
            _active_ingestions.discard(policy_id)
        if reservation is not None:
            reservation.release()


def _schedule_ingestion(background_tasks: BackgroundTasks, policy_id: str, authorization=None) -> None:
    """Persist and register a task before its response becomes visible."""
    user_id = authorization[0].id if authorization is not None else None
    with _lifecycle_lock:
        reservation = reserve_processing(user_id, policy_id)
        try:
            _check_processing_resources(policy_id, authorization[2] if authorization else None)
        except BaseException:
            reservation.release()
            raise
        try:
            write_ingest_status(policy_id, INGEST_PROCESSING, "parse")
            _active_ingestions.add(policy_id)
            background_tasks.add_task(_scheduled_ingestion, policy_id, authorization, reservation)
        except BaseException:
            reservation.release()
            _active_ingestions.discard(policy_id)
            write_ingest_status(policy_id, INGEST_FAILED, "parse", "无法启动处理任务")
            raise


def _uploaded_insured_person(name: str | None, relationship: str | None) -> InsuredPersonInfo | None:
    # Old clients can omit both fields. New clients must supply both together.
    if name is None and relationship is None:
        return None
    try:
        return InsuredPersonInfo(name=name or "", relationship=relationship or "")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="请填写有效的被保险人姓名（1–50字）和关系（1–20字）") from exc


@router.post("/upload", response_model=PolicyUploadResponse)
async def upload_policy(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(..., description="待上传的 PDF 保单文件"),
    insured_name: str | None = Form(default=None),
    insured_relationship: str | None = Form(default=None),
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    auth_store: AuthStore = Depends(get_auth_store),
) -> PolicyUploadResponse:
    """上传一份 PDF 保单，落盘后返回基础信息。"""
    person = _uploaded_insured_person(insured_name, insured_relationship)
    # 1. 文件名必须存在
    filename = file.filename
    if not filename:
        raise HTTPException(status_code=400, detail="缺少文件名")

    # 2. 扩展名必须是 .pdf
    if PurePosixPath(filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail=f"只接受 PDF 文件：{filename}")

    # 3. Content-Type 必须合理
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型：{content_type or '未知'}，只接受 PDF",
        )

    auth_store.reserve_upload(user.id, request.client.host if request.client else "unknown", 1)

    # 4. 生成唯一 ID，不使用原始文件名
    policy_id = str(uuid.uuid4())

    # 5. 落盘（service 内部校验 %PDF- 文件头、体积上限与空文件）
    try:
        size_bytes = await storage.save(policy_id, file)
    except PolicyStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    try:
        storage.save_metadata(policy_id, [filename], person.model_dump() if person else None)
        auth_store.bind_policy(policy_id, user.id)
    except Exception:
        shutil.rmtree(storage.policy_dir(policy_id), ignore_errors=True)
        raise

    # 6. 生产：标记 processing 并把重活交给后台任务（parse+chunk+index 会阻塞数十秒）
    #    同步先写 processing，保证客户端上传后立即轮询不会看到「未处理」。
    #    测试环境（AUTO_INGEST_ON_UPLOAD=false）跳过，避免污染真实 data 目录。
    # Upload only stores originals. Paid /analyze explicitly starts processing.

    return PolicyUploadResponse(
        policy_id=policy_id,
        original_filename=filename,
        content_type=content_type,
        size_bytes=size_bytes,
        status=STATUS_UPLOADED,
        insured_person=person,
        payment_required=settings.analysis_payment_required,
    )


def get_summary_cache() -> SummaryCacheStore:
    return SummaryCacheStore()


@router.get("")
def list_policies(
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    auth_store: AuthStore = Depends(get_auth_store),
    summary_cache: SummaryCacheStore = Depends(get_summary_cache),
) -> dict:
    """Return only this user's policies; unowned legacy files stay hidden."""
    policies = []
    owned_ids = auth_store.owned_policy_ids(user.id)
    with _lifecycle_lock:
        for item in storage.list_policies():
            if item["policy_id"] not in owned_ids:
                continue
            state = _effective_ingestion_status(item["policy_id"])
            policies.append({
                **item,
                **_public_ingestion_status(state),
                "payment_required": _analysis_payment(item["policy_id"], user, storage)["payment_required"],
                "summary_info": policy_list_summary_info(
                    item["policy_id"], state.get("status", "uploaded"), summary_cache,
                ),
            })
    return {"policies": policies}


@router.post("/upload-batch", response_model=PolicyBatchUploadResponse)
async def upload_policy_batch(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(..., description="同一份保单的有序 PDF/图片附件"),
    insured_name: str | None = Form(default=None),
    insured_relationship: str | None = Form(default=None),
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    auth_store: AuthStore = Depends(get_auth_store),
) -> PolicyBatchUploadResponse:
    person = _uploaded_insured_person(insured_name, insured_relationship)
    if not 1 <= len(files) <= settings.upload_batch_max_files:
        raise HTTPException(status_code=400, detail=f"附件数量须为 1 至 {settings.upload_batch_max_files} 个")

    filenames = []
    for index, upload in enumerate(files):
        filename = upload.filename or ""
        suffix = PurePosixPath(filename).suffix.lower()
        accepted_types = _BATCH_CONTENT_TYPES.get(suffix)
        if not filename or accepted_types is None:
            raise HTTPException(status_code=400, detail=f"第 {index + 1} 个附件格式不支持")
        content_type = (upload.content_type or "").split(";")[0].strip().lower()
        if content_type not in accepted_types:
            raise HTTPException(status_code=400, detail=f"第 {index + 1} 个附件类型不匹配")
        filenames.append(filename)

    auth_store.reserve_upload(user.id, request.client.host if request.client else "unknown", len(files))
    policy_id = str(uuid.uuid4())
    try:
        with processing_slot(user.id, policy_id):
            size_bytes = await storage.save_batch(policy_id, files)
        storage.save_metadata(policy_id, filenames, person.model_dump() if person else None)
        auth_store.bind_policy(policy_id, user.id)
    except PolicyStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception:
        shutil.rmtree(storage.policy_dir(policy_id), ignore_errors=True)
        raise

    # Upload only stores originals. Paid /analyze explicitly starts processing.

    return PolicyBatchUploadResponse(
        policy_id=policy_id,
        original_filename=filenames[0],
        content_type="application/pdf",
        size_bytes=size_bytes,
        status=STATUS_UPLOADED,
        attachment_count=len(files),
        insured_person=person,
        payment_required=settings.analysis_payment_required,
    )


@router.get("/{policy_id}/insured-person", dependencies=[Depends(require_policy_owner)])
def get_insured_person(policy_id: str, storage: PolicyStorage = Depends(get_storage)) -> dict:
    _validate_policy_id(policy_id)
    with _lifecycle_lock:
        if not storage.exists(policy_id):
            raise HTTPException(status_code=404, detail="保单不存在")
        return {"policy_id": policy_id, "insured_person": storage.read_insured_person(policy_id)}


@router.patch("/{policy_id}/insured-person", dependencies=[Depends(require_policy_owner)])
def update_insured_person(
    policy_id: str,
    person: InsuredPersonInfo,
    storage: PolicyStorage = Depends(get_storage),
) -> dict:
    _validate_policy_id(policy_id)
    with _lifecycle_lock:
        if not storage.exists(policy_id):
            raise HTTPException(status_code=404, detail="保单不存在")
        storage.update_insured_person(policy_id, person.model_dump())
    return {"policy_id": policy_id, "insured_person": person.model_dump()}


def _run_ingestion(policy_id: str) -> None:
    """后台 ingestion（由 FastAPI BackgroundTasks 在线程池执行）。

    绝不抛出到任务框架：任何异常都落成 failed 状态，便于 /status 与重试。
    """
    try:
        PolicyIngestionService().ingest(policy_id)
    except Exception as exc:  # noqa: BLE001 - 兜底记录，不让后台任务静默失败
        write_ingest_status(policy_id, INGEST_FAILED, None, str(exc))


@router.post("/{policy_id}/parse", response_model=PolicyParseResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def parse_policy(
    policy_id: str,
    parser: DocumentParserService = Depends(get_parser_service),
    user: AuthUser = Depends(require_analysis_payment),
    storage: PolicyStorage = Depends(get_storage),
) -> PolicyParseResponse:
    """解析 PDF 原生文本层并写出 parsed.json。

    本阶段只做原生文本解析，扫描件同样返回成功，仅以 needs_ocr 标记。
    """
    _validate_policy_id(policy_id)

    _mark_analysis_started(policy_id, user, storage)
    try:
        document = parser.parse_policy(policy_id)
    except DocumentParseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return PolicyParseResponse(
        policy_id=policy_id,
        status=STATUS_PARSED,
        page_count=document.page_count,
        total_characters=document.total_characters,
        needs_ocr=document.needs_ocr,
    )


@router.post("/{policy_id}/chunk", response_model=PolicyChunkResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def chunk_policy(
    policy_id: str,
    chunker: DocumentChunkerService = Depends(get_chunker_service),
    user: AuthUser = Depends(require_analysis_payment),
    storage: PolicyStorage = Depends(get_storage),
) -> PolicyChunkResponse:
    """对已解析的保单执行确定性分块，写出 chunks.json。

    前置条件：该保单已有 parsed.json（先调用 /parse）。
    parsed.json 只读；分块结果落在同目录的 chunks.json。
    """
    _validate_policy_id(policy_id)

    _mark_analysis_started(policy_id, user, storage)
    try:
        chunked = chunker.chunk_policy(policy_id)
    except DocumentChunkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return PolicyChunkResponse(
        policy_id=policy_id,
        status=STATUS_CHUNKED,
        chunk_count=chunked.chunk_count,
        chunk_size=chunked.chunk_size,
        chunk_overlap=chunked.chunk_overlap,
        total_characters=sum(c.character_count for c in chunked.chunks),
    )


@router.get("/{policy_id}/status", dependencies=[Depends(require_policy_owner)])
def get_ingestion_status(
    policy_id: str,
    user: AuthUser = Depends(get_current_user),
    storage: PolicyStorage = Depends(get_storage),
) -> dict:
    """Phase 10A：查询 ingestion 生命周期状态（Flutter 轮询用）。

    返回概念：
        {"policy_id", "status": "processing|ready|failed|uploaded",
         "stage": "parse|chunk|index|ready|null", "error": null}
    """
    _validate_policy_id(policy_id)
    with _lifecycle_lock:
        if not storage.exists(policy_id):
            raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")
        st = _effective_ingestion_status(policy_id)
    # 状态文件不存在但 PDF 已落盘 → 视为 uploaded（可触发 ingest）
    return {
        "policy_id": policy_id,
        **_public_ingestion_status(st),
        "updated_at": st.get("updated_at"),
        "payment_required": _analysis_payment(policy_id, user, storage)["payment_required"],
    }


@router.get("/{policy_id}/document", dependencies=[Depends(require_policy_owner)])
def get_policy_document(
    policy_id: str,
    storage: PolicyStorage = Depends(get_storage),
) -> FileResponse:
    _validate_policy_id(policy_id)
    if not storage.exists(policy_id):
        raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")
    return FileResponse(
        storage.policy_dir(policy_id) / "original.pdf",
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'inline; filename="original.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{policy_id}/document-text", dependencies=[Depends(require_policy_owner)])
def get_policy_document_text(
    policy_id: str,
    storage: PolicyStorage = Depends(get_storage),
    parser: DocumentParserService = Depends(get_read_parser_service),
) -> dict:
    _validate_policy_id(policy_id)
    if not storage.exists(policy_id):
        raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")
    try:
        document = parser.load_parsed(policy_id)
    except DocumentParseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if document is None:
        raise HTTPException(status_code=409, detail="保单尚未完成文本解析")
    layouts = get_pdf_layout(storage.policy_dir(policy_id) / 'original.pdf')
    projections = table_pages(storage.policy_dir(policy_id) / 'original.pdf')
    return {
        "policy_id": policy_id,
        "pages": [
            {"page_number": page.page_number, "text": page.text,
             "layout_kind": layouts[page.page_number].kind if page.page_number in layouts else 'unknown',
             "display_blocks": text_and_tables(page.text,page.page_number,projections.get(page.page_number))}
            for page in document.pages
        ],
        "page_count": document.page_count,
    }


@router.get("/{policy_id}/document-pages/{page_number}/image", dependencies=[Depends(require_policy_owner)])
def get_policy_page_image(policy_id: str, page_number: int,
    focus_visual: bool = False,
    table_index: int | None = Query(default=None,ge=0),
    storage: PolicyStorage = Depends(get_storage)) -> Response:
    _validate_policy_id(policy_id)
    if not storage.exists(policy_id):
        raise HTTPException(status_code=404, detail='保单不存在')
    try:
        image = render_original_page(storage.policy_dir(policy_id)/'original.pdf', page_number,focus_visual=focus_visual,table_index=table_index)
    except PageImageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    return Response(image,media_type='image/png',headers={'Cache-Control':'private, no-store',
        'X-Content-Type-Options':'nosniff'})


@router.post("/{policy_id}/analyze", dependencies=[Depends(require_analysis_payment)])
def analyze_policy(policy_id: str, background_tasks: BackgroundTasks,
                   storage: PolicyStorage = Depends(get_storage),
                   user: AuthUser = Depends(require_analysis_payment),
                   auth_store: AuthStore = Depends(get_auth_store)) -> dict:
    _validate_policy_id(policy_id)
    with _lifecycle_lock:
        if not storage.exists(policy_id):
            raise HTTPException(404, "保单不存在")
        current = _effective_ingestion_status(policy_id)
        if current.get("status") not in {INGEST_READY, INGEST_PROCESSING}:
            _schedule_ingestion(background_tasks, policy_id, (user, auth_store, storage))
            current = read_ingest_status(policy_id)
        return {"policy_id": policy_id, **_public_ingestion_status(current), "payment_required": False}


@router.post("/{policy_id}/retry", dependencies=[Depends(require_analysis_payment)])
def retry_policy_ingestion(
    policy_id: str,
    background_tasks: BackgroundTasks,
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(require_analysis_payment),
    auth_store: AuthStore = Depends(get_auth_store),
) -> dict:
    _validate_policy_id(policy_id)
    with _lifecycle_lock:
        if not storage.exists(policy_id):
            raise HTTPException(404, "保单不存在")
        current = _effective_ingestion_status(policy_id)
        if current.get("status") not in {INGEST_FAILED, INGEST_UPLOADED}:
            raise HTTPException(409, "保单当前状态不允许重试")
        _schedule_ingestion(background_tasks, policy_id, (user, auth_store, storage))
    return {"policy_id": policy_id, "status": INGEST_PROCESSING, "stage": "parse", "error": None}


@router.delete("/{policy_id}", dependencies=[Depends(require_policy_owner)])
def delete_policy(
    policy_id: str,
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    auth_store: AuthStore = Depends(get_auth_store),
) -> dict:
    """Phase 10A：彻底删除一份保单（用户删除权）。

    删除：原始 PDF、parsed 数据、chunks、Milvus 向量、状态 metadata。
    幂等：不存在的保单返回 404；已删除的再次删除返回 404。
    """
    _validate_policy_id(policy_id)

    # A running task may recreate parsed/vector data after deletion. Reject
    # deletion until it completes; the UI can retry once the status changes.
    with _lifecycle_lock, document_lock(policy_id):
        if policy_id in _active_ingestions:
            raise HTTPException(status_code=409, detail="保单正在处理，请完成后再删除")
        result = _delete_policy_data(policy_id, storage)
        try:
            # The history table references ownership with ON DELETE CASCADE.
            auth_store.unbind_policy(policy_id, user.id)
        except sqlite3.Error as exc:
            raise HTTPException(status_code=503, detail="删除未完成，请稍后重试") from exc
        return result


def _delete_policy_data(policy_id: str, storage: PolicyStorage) -> dict:
    """Delete while the lifecycle lock prevents a new retry from starting."""

    # The owner dependency is the authority for this route. A previous delete
    # may have removed original.pdf before a filesystem error; keep this path
    # retryable while ownership still exists.

    deleted = {
        "policy_id": policy_id,
        "upload": False,
        "parsed": False,
        "vector_deleted": False,
        "summary_deleted": False,
    }

    # Delete derived data first. Any failure keeps the source and ownership so
    # the user can retry. Milvus deletion is idempotent across retries.
    try:
        store = HybridMilvusStore()
        store.delete_policy(policy_id)
        deleted["vector_deleted"] = True
    except Exception as exc:  # noqa: BLE001 - fail closed on incomplete deletion
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试") from exc

    try:
        deleted["summary_deleted"] = SummaryCacheStore().delete(policy_id)
    except Exception as exc:  # noqa: BLE001 - keep source for retry
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试") from exc

    # Remove parsed/chunk/status files before the original PDF. If an ordinary
    # filesystem operation fails, retain ownership and report an error.
    parsed_dir = Path(settings.parsed_dir) / policy_id
    try:
        if parsed_dir.exists():
            shutil.rmtree(parsed_dir)
        deleted["parsed"] = not parsed_dir.exists()
    except OSError as exc:
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试") from exc
    if not deleted["parsed"]:
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试")

    upload_dir = storage.policy_dir(policy_id)
    try:
        if upload_dir.exists():
            shutil.rmtree(upload_dir)
        deleted["upload"] = not upload_dir.exists()
    except OSError as exc:
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试") from exc
    if not deleted["upload"]:
        raise HTTPException(status_code=503, detail="删除未完成，请稍后重试")

    return deleted


@router.get("/{policy_id}", response_model=PolicyStatusResponse,
            dependencies=[Depends(require_policy_owner)])
def get_policy(
    policy_id: str,
    user: AuthUser = Depends(get_current_user),
    storage: PolicyStorage = Depends(get_storage),
    parser: DocumentParserService = Depends(get_read_parser_service),
) -> PolicyStatusResponse:
    """查询保单状态。

    以磁盘上的文件作为依据（本阶段不接数据库）：
        有 original.pdf、无 parsed.json        → uploaded
        有 parsed.json 且 needs_ocr=false      → parsed
        有 parsed.json 且 needs_ocr=true       → needs_ocr
    """
    _validate_policy_id(policy_id)

    if not storage.exists(policy_id):
        raise HTTPException(status_code=404, detail=f"保单不存在：{policy_id}")

    parsed = parser.load_parsed(policy_id)
    if parsed is None:
        status = STATUS_UPLOADED
    else:
        status = STATUS_NEEDS_OCR if parsed.needs_ocr else STATUS_PARSED

    return PolicyStatusResponse(policy_id=policy_id, status=status,
                                payment_required=_analysis_payment(policy_id, user, storage)["payment_required"])


@router.post("/{policy_id}/index", response_model=PolicyIndexResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def index_policy(
    policy_id: str,
    indexer: DocumentIndexerService = Depends(get_indexer),
    user: AuthUser = Depends(require_analysis_payment),
    storage: PolicyStorage = Depends(get_storage),
) -> PolicyIndexResponse:
    """将已分块保单写入向量库（chunks.json → embedding → Milvus）。

    前置条件：该保单已有 chunks.json（先调用 /chunk）。
    索引成功返回 status=indexed；失败返回正确 HTTP 错误，保持 chunked 状态，
    不伪装成功。
    """
    _validate_policy_id(policy_id)

    _mark_analysis_started(policy_id, user, storage)
    try:
        indexed = indexer.index_policy(policy_id)
    except DocumentIndexerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return PolicyIndexResponse(
        policy_id=policy_id,
        indexed_chunks=indexed,
        status=STATUS_INDEXED,
    )


@router.post("/{policy_id}/search", response_model=PolicySearchResponse | PolicyRerankResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def search_policy(
    policy_id: str,
    body: SearchRequest,
    retriever: HybridRetriever = Depends(get_retriever),
    pipeline: RetrievalPipeline = Depends(get_reranker_pipeline),
    user: AuthUser = Depends(require_analysis_payment),
    storage: PolicyStorage = Depends(get_storage),
) -> PolicySearchResponse | PolicyRerankResponse:
    """在指定保单范围内检索 Top-K 相关 chunk。

    检索恒带 policy_id 过滤（数据隔离）。不提供 /ask、/chat、/rag（LLM 阶段未开始）。

    mode 路由：
        dense / sparse / hybrid → HybridRetriever（不重排）
        hybrid_rerank           → Hybrid TopN 候选 → Reranker → Final TopK
    """
    _validate_policy_id(policy_id)

    query = (body.query or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query 不能为空")

    top_k = body.top_k or settings.retrieval_default_top_k
    _mark_analysis_started(policy_id, user, storage)
    try:
        if body.mode == "hybrid_rerank":
            reranked = pipeline.retrieve_reranked(policy_id, query, mode="hybrid", top_k=top_k)
            return PolicyRerankResponse(
                policy_id=policy_id,
                query=query,
                top_k=top_k,
                candidate_k=pipeline.candidate_k,
                reranker=pipeline.reranker.name if pipeline.reranker else "none",
                results=reranked,
            )

        results = retriever.retrieve(policy_id, query, top_k=top_k, mode=body.mode)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="检索失败，请稍后重试") from exc

    return PolicySearchResponse(
        policy_id=policy_id,
        query=query,
        top_k=top_k,
        results=results,
    )


@router.get("/{policy_id}/history", response_model=PolicyHistoryPage,
            dependencies=[Depends(require_policy_owner)])
def get_policy_history(
    policy_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1),
    user: AuthUser = Depends(get_current_user),
    history: PolicyHistoryStore = Depends(get_policy_history_store),
    storage: PolicyStorage = Depends(get_storage),
) -> PolicyHistoryPage:
    """Newest completed exchanges first. Reading does not regenerate answers."""
    _validate_policy_id(policy_id)
    try:
        page = history.list_page(user.id, policy_id, limit=limit, before_id=before_id)
        for record in page.items:
            record.response = enrich_exchange_evidence(record.response, Path(settings.parsed_dir), storage.policy_dir(policy_id) / 'original.pdf')
        return page
    except HistoryPolicyNotFound:
        raise HTTPException(status_code=404, detail="保单不存在") from None
    except (sqlite3.Error, ValueError) as exc:
        raise HTTPException(status_code=503, detail="问答记录读取失败，请稍后重试") from exc


@router.post("/{policy_id}/ask", response_model=PolicyAskResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def ask_policy(
    policy_id: str,
    body: AskRequest,
    rag: RAGPipeline = Depends(get_rag_pipeline),
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    history: PolicyHistoryStore = Depends(get_policy_history_store),
) -> PolicyAskResponse:
    """统一产品问答接口（Phase 8C 端到端 RAG）。

    前端只需提供 policy_id（路径）+ query（请求体）。后端内部完整执行：
        hybrid 检索 → Reranker TopK → EvidencePack → AnswerGenerator(DeepSeek)
    不臆造合同事实；无证据时返回 insufficient_evidence=true（不调用 LLM）。
    真实 LLM 调用需要临时环境变量 DEEPSEEK_API_KEY，否则 provider 会 fail-fast。
    """
    _validate_policy_id(policy_id)

    query = (body.query or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query 不能为空")

    # 统一 existence + readiness 语义：不存在→404，未 ready→409（省一次付费调用）
    _require_ready_policy(policy_id, storage)

    _mark_analysis_started(policy_id, user, storage)
    try:
        grounded = rag.ask(policy_id, query)
    except RAGGenerationError as exc:
        # 受控错误：结构化输出校验失败且重试后仍无效；不暴露内部细节 / Key
        raise HTTPException(status_code=502, detail="生成回答时出错，请稍后重试") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="问答失败，请稍后重试") from exc

    response = PolicyAskResponse.from_grounded(
        policy_id=policy_id,
        query=query,
        grounded=grounded,
    )
    _save_policy_exchange(policy_id, user, history, response)
    return enrich_exchange_evidence(response, Path(settings.parsed_dir), storage.policy_dir(policy_id) / 'original.pdf')


def get_claim_pipeline() -> ClaimVerificationPipeline:
    """Phase 9.7 核查 pipeline 依赖，便于测试注入 fake。"""
    try:
        return build_claim_verification_pipeline()
    except RuntimeError as exc:
        if not str(exc).startswith((
            "DEEPSEEK_API_KEY is not configured",
            "openai package is not installed; cannot use DeepSeekClaimVerificationGenerator",
        )):
            raise
        raise HTTPException(503, "大模型服务尚未配置，请检查后端 API 配置") from None


@router.post("/{policy_id}/verify-claim", response_model=ClaimVerificationResponse,
             dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def verify_claim(
    policy_id: str,
    body: ClaimVerificationRequest,
    pipeline: ClaimVerificationPipeline = Depends(get_claim_pipeline),
    storage: PolicyStorage = Depends(get_storage),
    user: AuthUser = Depends(get_current_user),
    history: PolicyHistoryStore = Depends(get_policy_history_store),
) -> ClaimVerificationResponse:
    """Phase 9.7：核查一条销售说法是否被合同支持。

    薄 route：只做校验（policy 存在 / ready / claim 合法性）与错误映射，
    检索、LLM、verdict 逻辑全部在 ClaimVerificationPipeline 内。
    """
    _validate_policy_id(policy_id)

    # claim 校验：strip 后非空，且不得超过最大长度（不接受整篇 PDF 文本）
    claim = (body.claim or "").strip()
    if not claim:
        raise HTTPException(status_code=422, detail="claim 不能为空")
    if len(claim) > MAX_CLAIM_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"claim 长度不得超过 {MAX_CLAIM_LENGTH} 个字符",
        )

    # 与 /ask 共用同一套 existence + readiness 语义（不存在→404，未 ready→409）
    _require_ready_policy(policy_id, storage)

    _mark_analysis_started(policy_id, user, storage)
    try:
        result = pipeline.verify_claim(policy_id, claim)
    except ClaimVerificationError:
        # 受控错误：不暴露内部细节 / Key
        raise HTTPException(
            status_code=502, detail="核查说法时出错，请稍后重试"
        ) from None

    response = ClaimVerificationResponse.from_result(result)
    _save_policy_exchange(policy_id, user, history, response)
    return enrich_exchange_evidence(response, Path(settings.parsed_dir), storage.policy_dir(policy_id) / 'original.pdf')


def get_summary_pipeline() -> SummaryPipeline:
    """Phase 9.8 summary pipeline 依赖，便于测试注入 fake。"""
    try:
        return build_summary_pipeline()
    except RuntimeError as exc:
        if not str(exc).startswith((
            "DEEPSEEK_API_KEY is not configured",
            "openai package is not installed; cannot use DeepSeekSummaryGenerator",
        )):
            raise
        raise HTTPException(503, "大模型服务尚未配置，请检查后端 API 配置") from None


@router.get("/{policy_id}/summary", response_model=PolicySummaryResponse,
            dependencies=[Depends(require_analysis_payment), Depends(require_processing_slot)])
def get_policy_summary(
    policy_id: str,
    storage: PolicyStorage = Depends(get_storage),
    pipeline: SummaryPipeline = Depends(get_summary_pipeline),
    user: AuthUser = Depends(require_analysis_payment),
) -> PolicySummaryResponse:
    """Phase 9.8：保单体检（结构化 summary，带 citation，允许 not_found）。

    语义与 /ask、/verify-claim 一致：不存在→404，未 ready→409，ready→200。
    首次生成并缓存，之后直接返回缓存（schema 不兼容时重新生成）。
    """
    _validate_policy_id(policy_id)
    _require_ready_policy(policy_id, storage)

    _mark_analysis_started(policy_id, user, storage)
    try:
        result, generated_at, schema_version, _from_cache = pipeline.generate_or_get(
            policy_id
        )
    except SummaryRetrievalError:
        raise HTTPException(
            status_code=503, detail="本次条款检查未完成，暂时无法生成报告，请稍后重试"
        ) from None
    except SummaryGenerationError:
        raise HTTPException(
            status_code=502, detail="生成保单体检时出错，请稍后重试"
        ) from None

    return enrich_summary_evidence(
        PolicySummaryResponse.from_result(result, schema_version, generated_at),
        Path(settings.parsed_dir),
        storage.policy_dir(policy_id) / 'original.pdf',
    )
