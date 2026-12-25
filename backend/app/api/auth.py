"""Phone sign-in, revocable bearer sessions, and policy access dependencies."""

from __future__ import annotations

import re
import secrets
import os
import logging
from typing import Literal
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.services.auth_store import AuthRateLimited, AuthStore, AuthUser


router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)


class PhoneRequest(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, phone: str) -> str:
        normalized = re.sub(r"[\s-]", "", phone)
        if normalized.startswith("+86"):
            normalized = normalized[3:]
        if not re.fullmatch(r"1[3-9][0-9]{9}", normalized):
            raise ValueError("请输入有效的中国大陆手机号")
        return normalized


class VerifyRequest(PhoneRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")

class PasswordCodeRequest(PhoneRequest):
    purpose: Literal['register', 'reset', 'change']

class PasswordRequest(PhoneRequest):
    password: str = Field(min_length=8, max_length=128)

    @field_validator('password')
    @classmethod
    def valid_password(cls, value: str) -> str:
        if len(value.encode('utf-8')) > 256 or not value.strip():
            raise ValueError('密码长度不符合要求')
        return value

class SetPasswordRequest(PasswordRequest):
    purpose: Literal['register', 'reset', 'change']
    code: str = Field(pattern=r'^[0-9]{6}$')


class UserResponse(BaseModel):
    id: str
    phone: str


class SessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class SmsSender(Protocol):
    def send_code(self, phone: str, code: str) -> None: ...


def get_auth_store() -> AuthStore:
    return _cached_auth_store(settings.data_dir / "auth.sqlite3")


@lru_cache(maxsize=8)
def _cached_auth_store(path: Path) -> AuthStore:
    return AuthStore(path)


def get_sms_sender() -> SmsSender | None:
    """Keep SMS unavailable until the configured provider is ready."""
    from app.services.aliyun_sms import configured_sender
    return configured_sender()

def get_sms_auth_sender():
    from app.services.aliyun_sms_auth import configured_sms_auth
    return configured_sms_auth()


def get_bearer_token(authorization: str | None = Header(default=None)) -> str:
    scheme, separator, token = (authorization or "").partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token.strip()


def get_current_user(
    token: str = Depends(get_bearer_token),
    store: AuthStore = Depends(get_auth_store),
) -> AuthUser:
    user = store.user_for_token(token)
    if user is None or (user.is_mock and not _mock_auth_allowed()):
        raise HTTPException(
            status_code=401,
            detail="登录已失效，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def _mock_auth_allowed() -> bool:
    return (
        settings.app_env.strip().lower() in {"development", "test"}
        and settings.auth_mock_enabled
    )


def require_policy_owner(
    policy_id: str,
    user: AuthUser = Depends(get_current_user),
    store: AuthStore = Depends(get_auth_store),
) -> AuthUser:
    # 404 also hides whether a different user's policy_id exists.
    if not store.owns_policy(policy_id, user.id):
        raise HTTPException(status_code=404, detail="保单不存在")
    return user


@router.post("/sms/request")
def request_sms_code(
    body: PhoneRequest,
    request: Request,
    store: AuthStore = Depends(get_auth_store),
    sender: SmsSender | None = Depends(get_sms_sender),
) -> dict[str, str]:
    if settings.app_env.strip().lower() not in {'development', 'test'} or os.getenv('AUTH_LEGACY_SMS_TEST_ENABLED') != 'true':
        raise HTTPException(status_code=404, detail='接口不存在')
    if sender is None:
        raise HTTPException(status_code=503, detail="短信服务暂不可用")
    code = f"{secrets.randbelow(1_000_000):06d}"
    source_ip = request.client.host if request.client else "unknown"
    try:
        store.reserve_code(body.phone, code, source_ip)
    except AuthRateLimited:
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试", headers={"Retry-After": "3600"}) from None
    try:
        sender.send_code(body.phone, code)
    except Exception:
        store.discard_code(body.phone)
        raise HTTPException(status_code=503, detail="短信服务暂不可用") from None
    return {"message": "验证码已发送"}


@router.post("/sms/verify", response_model=SessionResponse)
def verify_sms_code(
    body: VerifyRequest,
    store: AuthStore = Depends(get_auth_store),
) -> SessionResponse:
    if settings.app_env.strip().lower() not in {'development', 'test'} or os.getenv('AUTH_LEGACY_SMS_TEST_ENABLED') != 'true':
        raise HTTPException(status_code=404, detail='接口不存在')
    result = store.verify_and_create_session(body.phone, body.code)
    if result is None:
        raise HTTPException(status_code=400, detail="验证码错误或已过期")
    token, user = result
    return SessionResponse(access_token=token, user=UserResponse(id=user.id, phone=user.phone))


def _change_user(phone: str, authorization: str | None, store: AuthStore) -> None:
    scheme, _, token = (authorization or '').partition(' ')
    user = store.user_for_token(token) if scheme.lower() == 'bearer' and token else None
    if user is None or user.is_mock or user.phone != phone:
        raise HTTPException(status_code=401, detail='请先登录本人账号')


@router.post('/password/code')
def request_password_code(body: PasswordCodeRequest, request: Request,
                          authorization: str | None = Header(default=None),
                          store: AuthStore = Depends(get_auth_store), sender=Depends(get_sms_auth_sender)):
    if body.purpose == 'change':
        _change_user(body.phone, authorization, store)
    if sender is None:
        raise HTTPException(status_code=503, detail='短信服务暂不可用')
    code = f'{secrets.randbelow(1_000_000):06d}'
    try:
        store.reserve_password_code(body.phone, body.purpose, code, request.client.host if request.client else 'unknown')
    except AuthRateLimited:
        raise HTTPException(status_code=429, detail='请求过于频繁，请稍后再试', headers={'Retry-After': '3600'}) from None
    try:
        sender.send_code(body.phone, code, body.purpose)
    except Exception as exc:
        store.discard_password_code(body.phone, code)
        error_code = getattr(exc, 'code', None)
        if not isinstance(error_code, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', error_code):
            error_code = type(exc).__name__
        logger.warning('短信认证发送失败，错误类型：%s', error_code)
        raise HTTPException(status_code=503, detail='短信服务暂不可用') from None
    return {'message': '验证码已发送'}


@router.post('/password/set', response_model=SessionResponse)
def set_password(body: SetPasswordRequest, authorization: str | None = Header(default=None),
                 store: AuthStore = Depends(get_auth_store)):
    if body.purpose == 'change':
        _change_user(body.phone, authorization, store)
    result = store.set_password_with_code(body.phone, body.purpose, body.code, body.password)
    if result is None:
        raise HTTPException(status_code=400, detail='验证码无效、已过期，或账号状态不符合要求')
    token, user = result
    return SessionResponse(access_token=token, user=UserResponse(id=user.id, phone=user.phone))


@router.post('/password/login', response_model=SessionResponse)
def password_login(body: PasswordRequest, request: Request, store: AuthStore = Depends(get_auth_store)):
    try:
        result = store.password_login(body.phone, body.password, request.client.host if request.client else 'unknown')
    except AuthRateLimited:
        raise HTTPException(status_code=429, detail='操作过于频繁，请稍后再试', headers={'Retry-After': '900'}) from None
    if result is None:
        raise HTTPException(status_code=401, detail='手机号或密码错误')
    token, user = result
    return SessionResponse(access_token=token, user=UserResponse(id=user.id, phone=user.phone))


@router.get("/me", response_model=UserResponse)
def auth_me(user: AuthUser = Depends(get_current_user)) -> UserResponse:
    return UserResponse(id=user.id, phone=user.phone)


@router.post("/logout")
def auth_logout(
    token: str = Depends(get_bearer_token),
    user: AuthUser = Depends(get_current_user),
    store: AuthStore = Depends(get_auth_store),
) -> dict[str, str]:
    del user
    store.revoke_token(token)
    return {"message": "已退出登录"}


@router.post("/mock-login", response_model=SessionResponse)
def mock_login(store: AuthStore = Depends(get_auth_store)) -> SessionResponse:
    if not _mock_auth_allowed():
        raise HTTPException(status_code=404, detail="接口不存在")
    token, user = store.create_mock_session()
    return SessionResponse(access_token=token, user=UserResponse(id=user.id, phone=user.phone))
