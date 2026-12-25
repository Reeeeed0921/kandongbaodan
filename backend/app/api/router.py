"""API 路由聚合入口。

后续业务接口前缀规划：
    POST /api/v1/policies/upload          # 上传保单
    POST /api/v1/policies/{policy_id}/ask # 针对保单提问
"""

from fastapi import APIRouter

from app.api.policies import router as policies_router
from app.api.auth import router as auth_router
from app.api.radar import router as radar_router
from app.api.payments import router as payments_router
from app.api.membership import router as membership_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(policies_router)
api_router.include_router(auth_router)
api_router.include_router(radar_router)
api_router.include_router(payments_router)
api_router.include_router(membership_router)


@api_router.get("/health", tags=["system"])
def api_health() -> dict[str, str]:
    """占位接口，用于验证 /api/v1 路由挂载是否正常。"""
    return {"status": "ok"}
