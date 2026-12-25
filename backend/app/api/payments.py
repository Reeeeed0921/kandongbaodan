"""Authenticated checkout plus a sandbox-only browser payment experience."""
from __future__ import annotations

import asyncio
import contextlib
import html
import os
import secrets
from functools import lru_cache
from urllib.parse import parse_qsl, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field, ConfigDict

from app.api.auth import get_current_user, get_bearer_token, get_auth_store
from app.config import settings
from app.services.auth_store import AuthUser
from app.payments.gateway import AlipayGateway, PaymentError, load_payment_config
from app.payments.service import PaymentService
from app.payments.store import PaymentStore

router = APIRouter(prefix="/payments", tags=["payments"])
COOKIE = "kdbd_payment_order"
DEMO_COOKIE = "kdbd_sandbox_session"


@lru_cache(maxsize=1)
def _service() -> PaymentService:
    return PaymentService(AlipayGateway(load_payment_config()), PaymentStore(settings.data_dir / "payments.sqlite3"))


def get_payment_service() -> PaymentService:
    try:
        return _service()
    except PaymentError as exc:
        raise HTTPException(503, "支付服务暂不可用，请稍后重试") from None


def admin_access(token: str = Depends(get_bearer_token)) -> None:
    expected = os.getenv("ALIPAY_ADMIN_TOKEN", "")
    if not expected or not secrets.compare_digest(token, expected):
        raise HTTPException(403, "需要支付管理员权限")


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=64)
    policy_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")


class RefundRequest(BaseModel):
    out_request_no: str = Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")
    amount: str = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    reason: str = Field(default="商家退款", min_length=1, max_length=128)


def public_order(order: dict) -> dict:
    return {k: order[k] for k in ("id", "policy_id", "sku", "subject", "amount", "status")}


def order_for_owner(service: PaymentService, order_id: str, owner: str) -> dict:
    order = service.store.get(order_id)
    if not order or order["owner"] != owner:
        raise HTTPException(404, "订单不存在")
    return order


def set_order_cookie(response: Response, token: str | None, service: PaymentService):
    if token:
        response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                            secure=urlsplit(service.config.return_url).scheme == "https",
                            max_age=86400, path="/api/v1/payments")


@router.get("/catalog")
def catalog(service: PaymentService = Depends(get_payment_service)):
    return service.catalog()


@router.post("/orders")
def create_order(body: OrderRequest, response: Response,
                 user: AuthUser = Depends(get_current_user),
                 auth_store = Depends(get_auth_store),
                 service: PaymentService = Depends(get_payment_service)):
    try:
        if body.policy_id:
            # Both ownership and the original must exist before any checkout or query.
            from app.services.policy_storage import PolicyStorage
            if not auth_store.owns_policy(body.policy_id, user.id) or not PolicyStorage().exists(body.policy_id):
                raise HTTPException(404, "保单不存在")
        order, token = service.create(user.id, body.sku, body.idempotency_key, policy_id=body.policy_id)
        if order["status"] in {"PAID", "CLOSED"}:
            return {"order": public_order(order), "payment_html": None}
        form = service.gateway.page_pay(order)
        set_order_cookie(response, token, service)
        return {"order": public_order(order), "payment_html": form}
    except PaymentError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/orders/{order_id}")
def query_order(order_id: str, user: AuthUser = Depends(get_current_user),
                service: PaymentService = Depends(get_payment_service)):
    order = order_for_owner(service, order_id, user.id)
    try:
        order = service.query(order)
    except PaymentError:
        pass
    return public_order(order)


@router.post("/orders/{order_id}/close")
def close_order(order_id: str, user: AuthUser = Depends(get_current_user),
                service: PaymentService = Depends(get_payment_service)):
    try:
        return public_order(service.close(order_for_owner(service, order_id, user.id)))
    except PaymentError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/orders/{order_id}/refund", dependencies=[Depends(admin_access)])
def refund_order(order_id: str, body: RefundRequest, service: PaymentService = Depends(get_payment_service)):
    order = service.store.get(order_id)
    if not order:
        raise HTTPException(404, "订单不存在")
    try:
        record = service.refund(order, body.out_request_no, body.amount, body.reason)
        return {k: record[k] for k in ("id", "order_id", "amount", "status")}
    except PaymentError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/refunds/{refund_id}", dependencies=[Depends(admin_access)])
def query_refund(refund_id: str, service: PaymentService = Depends(get_payment_service)):
    record = service.store.get_refund(refund_id)
    if not record:
        raise HTTPException(404, "退款不存在")
    try:
        record = service.refund_query(record)
    except PaymentError:
        pass
    return {k: record[k] for k in ("id", "order_id", "amount", "status")}


def unique_params(pairs) -> dict[str, str]:
    params = {}
    for key, value in pairs:
        if key in params:
            raise PaymentError("重复的支付参数")
        params[key] = value
    return params


@router.post("/alipay/notify", response_class=PlainTextResponse)
async def notify(request: Request):
    # Every failure, including unconfigured credentials and malformed bodies,
    # returns plain fail. Exceptions never expose the SDK's raw response.
    try:
        if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            return PlainTextResponse("fail")
        body = await request.body()
        if len(body) > 65536:
            return PlainTextResponse("fail")
        params = unique_params(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
        accepted = await asyncio.to_thread(_service().notify, params)
        return PlainTextResponse("success" if accepted else "fail")
    except Exception:
        return PlainTextResponse("fail")


def page(title: str, body: str, script: str = "") -> HTMLResponse:
    return HTMLResponse("<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)} · 看懂保单</title><style>"
        "body{margin:0;background:#f5f8f8;color:#193437;font:16px system-ui,sans-serif}"
        "main{max-width:560px;margin:12vh auto;padding:36px;background:white;border-radius:20px}"
        "p{line-height:1.7;color:#536b6d}button{background:#187c79;color:white;border:0;"
        "padding:14px 24px;font:inherit;border-radius:10px;cursor:pointer}"
        "button:disabled{opacity:.5}small{color:#6f8385}</style>"
        f"<main><small>看懂保单 · 支付宝</small><h1>{html.escape(title)}</h1>{body}</main>"
        f"<script>{script}</script></html>", headers={
            "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff"})


@router.get("/alipay/return", response_class=HTMLResponse)
async def payment_return(request: Request, service: PaymentService = Depends(get_payment_service)):
    if request.query_params:
        try:
            params = unique_params(request.query_params.multi_items())
            if not service.gateway.verify_params(params):
                return page("无法确认回跳信息", "<p>支付回跳信息校验失败，请从原订单查看结果。</p>")
            order = service.store.get(params.get("out_trade_no", ""))
            if not order:
                raise PaymentError("订单不存在")
            service.owned_context(order)
            if params.get("total_amount") and params["total_amount"] != order["amount"]:
                raise PaymentError("金额不一致")
            # A verified return only triggers query. It never marks paid.
            await asyncio.to_thread(service.query, order)
        except PaymentError:
            pass
    bound = service.store.for_token(request.cookies.get(COOKIE, ""))
    if not bound:
        return page("支付结果", "<p id='status'>尚无可确认的订单。请从原付款页面或订单列表查看支付结果。</p>")
    return page("正在确认支付结果", "<p id='status'>正在向支付宝核对付款状态，请稍候。</p>"
        "<p>关闭页面后，服务仍会继续核对。请以订单最终状态为准。</p>", """
const labels={PAID:'付款已确认',PENDING_PAYMENT:'等待付款，可稍后从订单查看',CLOSED:'订单已关闭',UNKNOWN:'付款结果仍在确认'};
async function check(){try{const r=await fetch('/api/v1/payments/alipay/browser-status',{credentials:'same-origin'});
if(!r.ok)throw Error();const data=await r.json();document.getElementById('status').textContent=labels[data.status]||'付款结果仍在确认';
if(!['PAID','CLOSED'].includes(data.status))setTimeout(check,5000)}catch(e){document.getElementById('status').textContent='暂时无法取得结果，后台仍会继续核对';setTimeout(check,10000)}}check();""")


@router.get("/alipay/browser-status")
def browser_status(request: Request, service: PaymentService = Depends(get_payment_service)):
    order = service.store.for_token(request.cookies.get(COOKIE, ""))
    if not order:
        raise HTTPException(404, "订单不存在")
    try:
        order = service.query(order)
    except PaymentError:
        pass
    return {"status": order["status"]}


@router.get("/alipay/experience", response_class=HTMLResponse)
def experience(request: Request, service: PaymentService = Depends(get_payment_service)):
    if service.config.environment != "sandbox":
        raise HTTPException(404, "页面不存在")
    response = page("沙箱收款体验", "<p>使用支付宝沙箱买家账号体验网页付款。本次金额为 0.01 元，仅使用沙箱资金。</p>"
        "<button id='pay'>前往支付宝沙箱付款</button><p id='message'></p>", """
document.getElementById('pay').onclick=async()=>{const button=document.getElementById('pay');button.disabled=true;
try{const r=await fetch('/api/v1/payments/alipay/experience',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({sku:'sandbox_experience',idempotency_key:crypto.randomUUID()})});
const data=await r.json();if(!r.ok)throw Error(data.detail||'暂时无法发起付款');
if(data.order.status==='PAID'){location.href='/api/v1/payments/alipay/return';return;}
const container=document.createElement('div');container.innerHTML=data.payment_html;document.body.appendChild(container);
const form=container.querySelector('form');if(!form)throw Error('付款页面暂不可用');form.submit();
}catch(e){document.getElementById('message').textContent=e.message;button.disabled=false}};""")
    session_token = request.cookies.get(DEMO_COOKIE, "")
    if not 32 <= len(session_token) <= 128:
        session_token = secrets.token_urlsafe(32)
    response.set_cookie(DEMO_COOKIE, session_token, httponly=True, samesite="strict",
                        secure=urlsplit(service.config.return_url).scheme == "https", max_age=3600,
                        path="/api/v1/payments/alipay/experience")
    return response


@router.post("/alipay/experience")
def experience_order(body: OrderRequest, request: Request, response: Response,
                      service: PaymentService = Depends(get_payment_service)):
    if service.config.environment != "sandbox":
        raise HTTPException(404, "页面不存在")
    origin = request.headers.get("origin", "")
    expected = service.config.return_url.removesuffix("/api/v1/payments/alipay/return")
    token = request.cookies.get(DEMO_COOKIE, "")
    if origin != expected or not token or len(token) < 32:
        raise HTTPException(403, "请从沙箱体验页重新发起付款")
    try:
        from app.payments.store import token_hash
        order, checkout_token = service.create("sandbox:" + token_hash(token), body.sku,
                                                body.idempotency_key, demo=True)
        if order["status"] in {"PAID", "CLOSED"}:
            return {"order": public_order(order), "payment_html": None}
        form = service.gateway.page_pay(order)
        set_order_cookie(response, checkout_token, service)
        return {"order": public_order(order), "payment_html": form}
    except PaymentError as exc:
        raise HTTPException(409, str(exc)) from None


async def reconciliation_loop():
    while True:
        try:
            await asyncio.to_thread(_service().reconcile)
        except Exception:
            # Configuration may be pending; never block unrelated app startup.
            pass
        await asyncio.sleep(15)


@contextlib.asynccontextmanager
async def payment_lifespan(app):
    from app.services.disk_monitor import disk_monitor_loop
    task = asyncio.create_task(reconciliation_loop())
    disk_task = asyncio.create_task(disk_monitor_loop())
    try:
        yield
    finally:
        task.cancel()
        disk_task.cancel()
        for pending in (task, disk_task):
            with contextlib.suppress(asyncio.CancelledError):
                await pending
