"""Server-owned membership status and trusted Alipay checkout."""
import os
import logging
import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import get_current_user
from app.api import payments
from app.payments.gateway import PaymentError, checkout_channel
from app.payments.membership_store import MembershipRequired
from app.config import settings
from app.services.auth_store import AuthUser
from app.services.radar_preview_quota import PreviewRadarQuota, radar_preview_enabled

router = APIRouter(prefix='/membership', tags=['membership'])


class MembershipOrderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    idempotency_key: str = Field(pattern=r'^[A-Za-z0-9_-]{8,64}$')


def radar_unlimited_enabled(user: AuthUser) -> bool:
    """Only the server's local mock identity gets unrestricted preview work."""
    return radar_preview_enabled(settings) and user.is_mock


def membership_status(user):
    state = dict(active=False, expires_at=None, analysis_remaining=0, analysis_total=3,
                 radar_daily_limit=2, radar_used_today=0, radar_remaining_today=0,
                 available=False, environment=None, sku=os.getenv('ALIPAY_MEMBERSHIP_SKU','membership_month'),
                 subject='月度会员（30天）', amount=None, order=None, message=None,
                 radar_preview=False, radar_unlimited=False)
    try:
        service = payments._service()
        state['environment'] = service.config.environment
        state.update(service.store.membership_state(user.id, service.config.app_id, service.config.environment))
        order = service.store.membership_order(user.id, service.config.app_id, service.config.environment)
        state['order'] = payments.public_order(order) if order else None
        state.update(service.membership_product())
        state['available'] = True
    except (PaymentError, sqlite3.Error):
        state['message'] = '会员收款服务暂未就绪，请稍后再试'
    if radar_unlimited_enabled(user):
        state.update(radar_preview=True, radar_unlimited=True,
                     radar_daily_limit=0, radar_used_today=0, radar_remaining_today=0)
    elif radar_preview_enabled(settings):
        try:
            state.update(PreviewRadarQuota(settings.data_dir / 'radar_preview.sqlite3').state(user.id))
            state['radar_preview'] = True
        except sqlite3.Error:
            state['message'] = '本地雷达预览暂不可用，请稍后再试'
    return state


@router.get('')
def get_membership(user: AuthUser = Depends(get_current_user)):
    return membership_status(user)


@router.post('/payment')
def membership_payment(body: MembershipOrderRequest, response: Response, request: Request,
                       user: AuthUser = Depends(get_current_user)):
    stage = 'load_config'
    logging.getLogger(__name__).warning('payment_attempt kind=membership')
    try:
        service = payments._service()
        stage = 'create_order'
        if service.store.membership_state(user.id, service.config.app_id, service.config.environment)['active']:
            raise HTTPException(409, '您已是会员，暂不支持重复购买')
        order, token = service.create(user.id, service.membership_sku(), body.idempotency_key,
                                      checkout_channel=checkout_channel(request.headers.get('user-agent', '')))
        stage = 'build_form'
        form = None if order['status'] in {'PAID','CLOSED'} else service.gateway.page_pay(order)
        payments.set_order_cookie(response, token, service)
        return {'order': payments.public_order(order), 'payment_html': form}
    except PaymentError as exc:
        logging.getLogger(__name__).warning('payment_attempt_failed kind=membership stage=%s', stage)
        raise HTTPException(409, str(exc)) from None


class RadarQuota:
    def __init__(self, service):
        self.service = service

    def reserve(self, owner, job_id):
        self.service.store.reserve_radar(owner, job_id, self.service.config.app_id,
                                         self.service.config.environment)

    def release(self, job_id):
        self.service.store.release_radar(job_id)

    def finish(self, job_id):
        self.service.store.finish_radar(job_id)


def radar_quota(user: AuthUser):
    if radar_unlimited_enabled(user):
        return None
    if radar_preview_enabled(settings):
        try:
            return PreviewRadarQuota(settings.data_dir / 'radar_preview.sqlite3')
        except sqlite3.Error:
            raise HTTPException(503, '本地雷达预览暂不可用，请稍后再试') from None
    if not settings.membership_required:
        return None
    try:
        service = payments._service()
        state = service.store.membership_state(user.id, service.config.app_id, service.config.environment)
        if not state['active']:
            raise MembershipRequired()
        return RadarQuota(service)
    except (PaymentError, sqlite3.Error):
        raise HTTPException(403, '您还不是会员，没有搜索机会') from None


def radar_history_quota():
    """Release interrupted reservations while preserving access to saved results."""
    if radar_preview_enabled(settings):
        try:
            return PreviewRadarQuota(settings.data_dir / 'radar_preview.sqlite3')
        except sqlite3.Error:
            return None
    if not settings.membership_required:
        return None
    try:
        return RadarQuota(payments._service())
    except (PaymentError, sqlite3.Error):
        return None
