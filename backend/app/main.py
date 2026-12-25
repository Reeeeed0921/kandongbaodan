"""FastAPI 应用入口。"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from app.security import security_responses, validation_error
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from functools import lru_cache
from pathlib import Path
from app.services.rate_limits import Budget, QuotaStore, RateLimited

from app.api.router import api_router
from app.config import settings
from app.api.payments import payment_lifespan


def cors_options(app_env: str, origins: str) -> dict:
    """Restrict browser origins while allowing local frontend development."""
    configured = [origin.strip().rstrip("/") for origin in origins.split(",") if origin.strip()]
    if "*" in configured:
        raise ValueError("CORS_ALLOW_ORIGINS must list exact browser origins; '*' is not allowed")
    return {
        "allow_origins": configured,
        "allow_origin_regex": (
            r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?$"
            if app_env == "development"
            else None
        ),
        "allow_methods": ["GET", "POST", "PATCH", "OPTIONS", "DELETE"],
        "allow_headers": ["Content-Type", "Authorization"],
    }

app = FastAPI(
    lifespan=payment_lifespan,
    title="看懂保单 API",
    description="看懂保单 Web 与移动端后端服务",
    version="0.1.0",
)


@app.middleware("http")
async def no_store_policy_responses(request: Request, call_next):
    """Policy lists, analysis and documents contain private account data."""
    response = await call_next(request)
    path = request.url.path
    if (
        path == "/api/v1/policies"
        or path.startswith("/api/v1/policies/")
        or path == "/api/v1/membership"
        or path.startswith("/api/v1/membership/")
        or path == "/api/v1/radar"
        or path.startswith("/api/v1/radar/")
        or path.startswith("/api/v1/payments")
    ):
        response.headers["Cache-Control"] = "private, no-store"
    if path.startswith("/api/v1/payments"):
        # Uvicorn formats its access log after the app returns. Signed return
        # query strings must not appear there; handlers already consumed them.
        request.scope["query_string"] = b""
    return response

app.include_router(api_router)


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    """服务根路径，用于快速确认后端是否运行。"""
    return {"message": "看懂保单后端运行正常"}


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """健康检查接口。"""
    return {"status": "ok"}


@lru_cache(maxsize=8)
def _request_quotas(path: Path) -> QuotaStore:
    return QuotaStore(path)


@app.exception_handler(RateLimited)
async def quota_exceeded(request: Request, exc: RateLimited):
    return JSONResponse(status_code=429, content={"detail": str(exc)},
                        headers={"Retry-After": str(exc.retry_after), "Cache-Control": "no-store"})


@app.middleware("http")
async def limit_requests(request: Request, call_next):
    # Uvicorn accepts forwarding headers only from the trusted local proxy.
    # Never read X-Forwarded-For supplied directly by the caller here.
    source = request.client.host if request.client else "unknown"
    try:
        is_upload = request.url.path.rstrip('/') in {'/api/v1/policies/upload', '/api/v1/policies/upload-batch'}
        if is_upload:
            from app.services.disk_monitor import require_disk_space, DiskSpaceLow
            import tempfile
            try:
                for path in (settings.uploads_dir, tempfile.gettempdir()):
                    await run_in_threadpool(require_disk_space, path, settings.max_upload_bytes * 2)
            except DiskSpaceLow as exc:
                return JSONResponse(status_code=503, content={'detail': exc.detail}, headers=exc.headers)
        store = _request_quotas(settings.data_dir / "rate_limits.sqlite3")
        budgets = [Budget('site:ip:minute:' + source, settings.site_ip_minute_limit)]
        if is_upload:
            # Check before FastAPI parses multipart bodies, even for anonymous calls.
            budgets.append(Budget('upload:request:ip:minute:' + source, settings.upload_ip_minute_limit))
        await run_in_threadpool(store.consume, budgets)
    except RateLimited as exc:
        return await quota_exceeded(request, exc)
    return await call_next(request)


# Wrap rate limiting and routes; CORS sits outside to cover sanitized failures.
app.add_exception_handler(RequestValidationError, validation_error)
app.middleware("http")(security_responses)

app.add_middleware(CORSMiddleware, **cors_options(settings.app_env, settings.cors_allow_origins))
