"""Authenticated, read-only Radar feed and user state endpoints for Flutter."""

from __future__ import annotations

from functools import lru_cache
import json
import sqlite3
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query
from pydantic import BaseModel, ConfigDict, Field
from app.api.auth import get_current_user
from app.api import payments
from app.api.membership import radar_quota, radar_history_quota, radar_unlimited_enabled
from app.payments.membership_store import MembershipRequired, RadarQuotaExceeded
from app.config import settings
from app.schemas.radar import RadarEventType
from app.schemas.radar_api import (
    RadarEventDetailResponse,
    RadarFeedPageResponse,
    RadarOverviewResponse,
    RadarUserStatePatch,
    RadarUserStateResponse,
    RadarPolicyListResponse,
    RadarPolicyDetailResponse,
)
from app.payments.gateway import PaymentError
from app.services.policy_storage import METADATA_FILENAME
from app.services.auth_store import AuthUser
from app.services.radar_api import RadarAPIService, RadarCursorError
from app.services.radar_explanation import RadarExplanationService
from app.services.radar_matching import RadarMatchingService
from app.services.radar_store import RadarAccessError, RadarStore
from app.services.radar_discovery_jobs import DiscoveryRequest, DiscoveryBusy, RadarDiscoveryJobs


router = APIRouter(prefix="/radar", tags=["radar"])


@lru_cache(maxsize=8)
def _discovery_jobs(path: Path) -> RadarDiscoveryJobs:
    return RadarDiscoveryJobs(path, settings,
        on_completed=lambda owner: _cached_radar_api_service(path).discovery_matcher.compare(owner))


def get_discovery_jobs() -> RadarDiscoveryJobs:
    return _discovery_jobs(settings.data_dir / 'auth.sqlite3')


class DiscoveryFavoritePatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job_id: str = Field(max_length=128)
    url: str = Field(min_length=1, max_length=4096)
    saved: bool


@router.get('/favorites')
def list_favorites(user: AuthUser = Depends(get_current_user),
                   jobs: RadarDiscoveryJobs = Depends(get_discovery_jobs)):
    return {'items': jobs.favorites(user.id)}


@router.post('/favorites')
def update_favorite(body: DiscoveryFavoritePatch, user: AuthUser = Depends(get_current_user),
                    jobs: RadarDiscoveryJobs = Depends(get_discovery_jobs)):
    try:
        jobs.set_favorite(user.id, body.job_id, body.url, body.saved)
    except LookupError:
        raise HTTPException(404, '资讯不存在') from None
    return {'saved': body.saved}


@router.post('/discovery', status_code=202)
def start_discovery(body: DiscoveryRequest, user: AuthUser = Depends(get_current_user),
                    jobs: RadarDiscoveryJobs = Depends(get_discovery_jobs)):
    try:
        quota = radar_quota(user)
        if radar_unlimited_enabled(user):
            return jobs.start(user.id, body, skip_cooldown=True)
        return jobs.start(user.id, body, quota=quota) if quota else jobs.start(user.id, body)
    except MembershipRequired as error:
        raise HTTPException(403, str(error)) from None
    except RadarQuotaExceeded as error:
        raise HTTPException(429, str(error)) from None
    except DiscoveryBusy as error:
        raise HTTPException(status_code=429, detail=str(error), headers={'Retry-After': '30'}) from None


@router.get('/discovery/latest')
def latest_discovery(category: str = 'regulation', lookback_days: int = 90,
                     user: AuthUser = Depends(get_current_user),
                     jobs: RadarDiscoveryJobs = Depends(get_discovery_jobs)):
    try:
        request = DiscoveryRequest(category=category, lookback_days=lookback_days)
    except ValueError:
        raise HTTPException(status_code=422, detail='无效的搜索条件') from None
    return jobs.latest(user.id, request, quota=radar_history_quota())


@router.get('/discovery/{job_id}')
def read_discovery(job_id: Annotated[str, PathParam(min_length=1, max_length=128)],
                   user: AuthUser = Depends(get_current_user),
                   jobs: RadarDiscoveryJobs = Depends(get_discovery_jobs)):
    result = jobs.get(user.id, job_id, quota=radar_history_quota())
    if result is None:
        raise HTTPException(status_code=404, detail='搜索记录不存在')
    return result


@lru_cache(maxsize=8)
def _cached_radar_api_service(database_path: Path) -> RadarAPIService:
    store = RadarStore(database_path)
    matching = RadarMatchingService(store)
    explanation = RadarExplanationService(store, matching)
    return RadarAPIService(store, matching, explanation,
        summary_access=lambda user_id, policy_id: _radar_summary_access(
            user_id, policy_id, matching.policy_storage, matching.status_reader))


def _radar_summary_access(user_id, policy_id, storage, status_reader) -> bool:
    """Read persisted grants only: viewing Radar must never buy or spend a credit."""
    if not settings.analysis_payment_required:
        return True
    try:
        metadata = json.loads((storage.policy_dir(policy_id) / METADATA_FILENAME).read_text(encoding='utf-8'))
        marked = isinstance(metadata, dict) and metadata.get('analysis_payment_required') is True
    except (OSError, ValueError):
        marked = False
    if not marked and status_reader(policy_id).get('status') == 'ready':
        return True
    try:
        service = payments._service()
        app_id, environment = service.config.app_id, service.config.environment
        if service.store.analysis_authorized(user_id, policy_id, app_id, environment):
            return True
        with service.store.connect() as db:
            # Credits merely available for a new analysis do not authorize
            # cached preview output. Only an already bound policy grant does.
            return db.execute('''SELECT 1 FROM membership_policy_grants g
              JOIN membership_terms m ON m.order_id=g.membership_order_id
              JOIN payment_orders o ON o.id=m.order_id JOIN payment_receipts r ON r.order_id=o.id
              WHERE g.owner=? AND g.policy_id=? AND g.app_id=? AND g.environment=?
                AND m.owner=g.owner AND m.app_id=g.app_id AND m.environment=g.environment
                AND o.owner=g.owner AND o.app_id=g.app_id AND o.environment=g.environment
                AND o.membership_purchase=1 AND o.status='PAID' LIMIT 1''',
              (user_id, policy_id, app_id, environment)).fetchone() is not None
    except (PaymentError, sqlite3.Error):
        return False


def get_radar_api_service() -> RadarAPIService:
    """Single override point for temporary-database HTTP tests."""
    return _cached_radar_api_service(settings.data_dir / "auth.sqlite3")


@router.post('/discovery/match-policies')
def match_discovered_policies(user: AuthUser = Depends(get_current_user),
                             service: RadarAPIService = Depends(get_radar_api_service)):
    """Compare saved sources locally; never starts search or spends search quota."""
    return service.discovery_matcher.compare(user.id)


@router.get('/policies', response_model=RadarPolicyListResponse)
def radar_policies(user: AuthUser = Depends(get_current_user),
                   service: RadarAPIService = Depends(get_radar_api_service)):
    return service.policy_list(user.id)


@router.get('/policies/{policy_id}', response_model=RadarPolicyDetailResponse)
def radar_policy_detail(
    policy_id: Annotated[str, PathParam(pattern=r'^[A-Za-z0-9_-]{1,128}$')],
    event_type: RadarEventType | None = None,
    user: AuthUser = Depends(get_current_user),
    service: RadarAPIService = Depends(get_radar_api_service),
):
    result = service.policy_detail(policy_id, user.id, event_type=event_type)
    if result is None:
        raise HTTPException(404, '保单不存在')
    return result


@router.get("/overview", response_model=RadarOverviewResponse)
def radar_overview(
    user: AuthUser = Depends(get_current_user),
    service: RadarAPIService = Depends(get_radar_api_service),
) -> RadarOverviewResponse:
    return service.overview(user.id)


@router.get("/feed", response_model=RadarFeedPageResponse)
def radar_feed(
    tab: Literal["mine", "industry"] = "mine",
    limit: Annotated[int, Query(ge=1, le=RadarAPIService.MAX_PAGE_SIZE)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    event_type: RadarEventType | None = None,
    user: AuthUser = Depends(get_current_user),
    service: RadarAPIService = Depends(get_radar_api_service),
) -> RadarFeedPageResponse:
    try:
        return service.feed(
            user.id, tab=tab, limit=limit, cursor=cursor, event_type=event_type
        )
    except RadarCursorError:
        raise HTTPException(status_code=422, detail="无效的分页游标") from None


@router.get("/events/{event_id}", response_model=RadarEventDetailResponse)
def radar_event_detail(
    event_id: Annotated[str, PathParam(min_length=1, max_length=128)],
    user: AuthUser = Depends(get_current_user),
    service: RadarAPIService = Depends(get_radar_api_service),
) -> RadarEventDetailResponse:
    result = service.event_detail(event_id, user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="事件不存在")
    return result


@router.patch("/events/{event_id}/user-state", response_model=RadarUserStateResponse)
def radar_patch_user_state(
    event_id: Annotated[str, PathParam(min_length=1, max_length=128)],
    body: RadarUserStatePatch,
    user: AuthUser = Depends(get_current_user),
    service: RadarAPIService = Depends(get_radar_api_service),
) -> RadarUserStateResponse:
    try:
        return service.update_user_state(
            event_id, user.id, is_read=body.is_read, is_saved=body.is_saved
        )
    except RadarAccessError:
        raise HTTPException(status_code=404, detail="事件不存在") from None

