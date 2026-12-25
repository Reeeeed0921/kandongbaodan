"""Local preview permits bounded Radar work without creating membership/payment rights."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from app.api import membership, payments, radar
from app.api.auth import get_current_user
from app.config import Settings, settings
from app.payments.gateway import PaymentError
from app.payments.membership_store import RadarQuotaExceeded
from app.services.auth_store import AuthUser
from app.services.radar_discovery_jobs import DiscoveryRequest, RadarDiscoveryJobs
from app.services.radar_preview_quota import PreviewRadarQuota, radar_preview_enabled
from app.services.radar_web import UpstreamError


@pytest.mark.parametrize('environment,host,flag,expected', [
    ('development','127.0.0.1',True,True), ('development','::1',True,True),
    ('development','localhost',True,True), ('development','127.0.0.2',True,True),
    ('production','127.0.0.1',True,False), ('prod','127.0.0.1',True,False),
    ('test','127.0.0.1',True,False), ('development','0.0.0.0',True,False),
    ('development','192.168.1.2',True,False), ('development','example.com',True,False),
    ('development','localhost.example.com',True,False), ('development','127.0.0.1',False,False),
])
def test_preview_only_explicit_development_loopback(environment,host,flag,expected):
    config=SimpleNamespace(app_env=environment,api_host=host,radar_local_preview_enabled=flag)
    assert radar_preview_enabled(config) is expected
    assert Settings(_env_file=None).radar_local_preview_enabled is False


@pytest.fixture
def preview_api(tmp_path, monkeypatch):
    for field,value in [('app_env','development'),('api_host','127.0.0.1'),
                        ('radar_local_preview_enabled',True),('membership_required',True),
                        ('data_dir',tmp_path/'data')]:
        monkeypatch.setattr(settings,field,value)
    now=[datetime(2026,11,15,4,tzinfo=timezone.utc).timestamp()]
    queued,calls=[],[]
    def preview_ledger(path):
        return PreviewRadarQuota(path,clock=lambda:now[0])
    monkeypatch.setattr(membership,'PreviewRadarQuota',preview_ledger)
    def payment_unavailable():
        raise PaymentError('official payment SDK unavailable in isolated test')
    monkeypatch.setattr(payments,'_service',payment_unavailable)
    class Web:
        def __init__(self,config,budget):self.budget=budget
        def search(self,query,count):
            self.budget.take('search');calls.append('search');return []
        def close(self):pass
    class Classifier:
        def __init__(self,*args):pass
        def close(self):pass
    jobs=RadarDiscoveryJobs(settings.data_dir/'auth.sqlite3',Settings(_env_file=None),clock=lambda:now[0],
                            submit=queued.append,web_factory=Web,classifier_factory=Classifier)
    def identity(authorization: str | None=Header(default=None)):
        if authorization not in {'Bearer first','Bearer second','Bearer mock'}:
            raise HTTPException(401,'请先登录')
        return AuthUser(authorization.split()[1], '00000000000' if authorization == 'Bearer mock' else 'isolated-user')
    app=FastAPI()
    app.include_router(membership.router,prefix='/api/v1')
    app.include_router(radar.router,prefix='/api/v1')
    app.dependency_overrides[get_current_user]=identity
    app.dependency_overrides[radar.get_discovery_jobs]=lambda:jobs
    with TestClient(app) as client:
        yield client,jobs,queued,calls,now,preview_ledger(settings.data_dir/'radar_preview.sqlite3')


def state(case,owner='first'):
    return case[0].get('/api/v1/membership',headers={'Authorization':'Bearer '+owner}).json()


def search(case,body=None,owner='first'):
    return case[0].post('/api/v1/radar/discovery',json=body or {},headers={'Authorization':'Bearer '+owner})


def test_nonmember_preview_works_without_payment_sdk_or_membership(preview_api):
    client,jobs,queued,calls,now,ledger=preview_api
    before=state(preview_api)
    assert before['radar_preview'] and not before['active']
    assert before['analysis_remaining']==0 and not before['available']
    assert before['order'] is None and before['expires_at'] is None
    assert before['radar_remaining_today']==2
    response=search(preview_api)
    assert response.status_code==202,response.text
    assert len(queued)==1 and not calls
    assert state(preview_api)['radar_remaining_today']==1
    queued.pop()()
    assert calls==['search']
    assert state(preview_api)['radar_used_today']==1
    assert ledger.path != jobs.path
    with ledger.connect() as db:
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables=={'radar_preview_usage'}
    assert not (settings.data_dir/'payments.sqlite3').exists()
    assert client.post('/api/v1/radar/discovery',json={}).status_code==401


def test_cached_running_and_history_reuse_is_free_but_force_search_spends_slot(preview_api):
    client,jobs,queued,calls,now,ledger=preview_api
    first=search(preview_api).json()
    assert search(preview_api,{'force_refresh':True}).json()['id']==first['id']
    assert state(preview_api)['radar_used_today']==1 and len(queued)==1
    queued.pop()()
    assert search(preview_api).json()['cached']
    now[0]+=31
    fresh=search(preview_api,{'force_refresh':True})
    assert fresh.status_code==202 and fresh.json()['id']!=first['id']
    queued.pop()()
    now[0]+=31
    assert state(preview_api)['radar_remaining_today']==0
    assert search(preview_api,{'force_refresh':True}).status_code==429
    assert search(preview_api).json()['cached']
    assert client.get('/api/v1/radar/discovery/'+first['id'],headers={'Authorization':'Bearer first'}).status_code==200
    assert client.get('/api/v1/radar/discovery/'+first['id'],headers={'Authorization':'Bearer second'}).status_code==404
    assert state(preview_api,'second')['radar_remaining_today']==2
    assert len(calls)==2


def test_unavailable_service_submit_failure_and_interrupted_jobs_release_slots(preview_api):
    client,jobs,queued,calls,now,ledger=preview_api
    class Broken:
        def __init__(self,*args):raise UpstreamError('missing_search_api_key')
    original_web=jobs.web_factory
    jobs.web_factory=Broken
    search(preview_api)
    queued.pop()()
    assert state(preview_api)['radar_remaining_today']==2
    jobs.web_factory=original_web
    now[0]+=31
    submit=jobs.submit
    def cannot_submit(callback):raise RuntimeError('isolated worker unavailable')
    jobs.submit=cannot_submit
    assert search(preview_api).json()['status']=='failed'
    assert state(preview_api)['radar_remaining_today']==2
    jobs.submit=submit
    now[0]+=31
    running=search(preview_api).json()
    assert state(preview_api)['radar_remaining_today']==1
    now[0]+=301
    result=client.get('/api/v1/radar/discovery/'+running['id'],headers={'Authorization':'Bearer first'})
    assert result.json()['status']=='failed'
    assert state(preview_api)['radar_remaining_today']==2
    queued.clear()


@pytest.mark.parametrize('environment,host,flag',[
    ('production','127.0.0.1',True),('development','0.0.0.0',True),('development','127.0.0.1',False),
])
def test_disabled_or_production_preview_still_requires_real_membership(preview_api,monkeypatch,environment,host,flag):
    monkeypatch.setattr(settings,'app_env',environment)
    monkeypatch.setattr(settings,'api_host',host)
    monkeypatch.setattr(settings,'radar_local_preview_enabled',flag)
    result=search(preview_api)
    assert result.status_code==403
    assert result.json()['detail']=='您还不是会员，没有搜索机会'
    assert not state(preview_api)['radar_preview']
    assert not preview_api[2] and not preview_api[3]


def test_preview_ledger_persists_idempotently_and_isolates_owner_and_day(tmp_path):
    now=[datetime(2026,11,15,15,59,tzinfo=timezone.utc).timestamp()]
    ledger=PreviewRadarQuota(tmp_path/'preview.sqlite3',clock=lambda:now[0])
    ledger.reserve('first','first-job');ledger.reserve('first','first-job')
    ledger.finish('first-job');ledger.release('first-job')
    restarted=PreviewRadarQuota(ledger.path,clock=lambda:now[0])
    assert restarted.state('first')['radar_used_today']==1
    with pytest.raises(PaymentError):restarted.reserve('second','first-job')
    assert restarted.state('second')['radar_used_today']==0
    restarted.reserve('first','second-job')
    with pytest.raises(RadarQuotaExceeded):restarted.reserve('first','too-many')
    now[0]+=61  # Shanghai midnight, not UTC midnight.
    assert restarted.state('first')['radar_remaining_today']==2
    restarted.reserve('first','new-day-job')
    restarted.release('second-job');restarted.release('second-job')
    assert restarted.state('first')['radar_used_today']==1
    now[0]+=601
    assert restarted.state('first')['radar_remaining_today']==2
    restarted.finish('new-day-job')  # An expired reservation cannot reconsume.
    assert restarted.state('first')['radar_remaining_today']==2


def test_preview_quota_reservation_is_atomic_under_parallel_requests(tmp_path):
    ledger=PreviewRadarQuota(tmp_path/'preview.sqlite3')
    def reserve(index):
        try:ledger.reserve('first','parallel-'+str(index));return True
        except RadarQuotaExceeded:return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        allowed=list(pool.map(reserve,range(20)))
    assert sum(allowed)==2
    assert ledger.state('first')['radar_remaining_today']==0


def test_orphan_recovery_preserves_a_slow_search_with_fresh_heartbeat(tmp_path):
    import sqlite3
    now=[1_800_000_000.0]
    ledger=PreviewRadarQuota(tmp_path/'radar_preview.sqlite3',clock=lambda:now[0])
    ledger.reserve('first','slow-job')
    with sqlite3.connect(tmp_path/'auth.sqlite3') as db:
        db.execute('CREATE TABLE radar_web_jobs(id TEXT PRIMARY KEY,status TEXT,touched REAL)')
        db.execute('INSERT INTO radar_web_jobs VALUES (?,?,?)',('slow-job','running',now[0]))
    now[0]+=601
    with sqlite3.connect(tmp_path/'auth.sqlite3') as db:
        db.execute('UPDATE radar_web_jobs SET touched=? WHERE id=?',(now[0]-10,'slow-job'))
    assert ledger.state('first')['radar_used_today']==1
    now[0]+=301
    assert ledger.state('first')['radar_used_today']==0


def test_mock_account_preview_is_unlimited_after_old_quota_is_exhausted(preview_api):
    client,jobs,queued,calls,now,ledger=preview_api
    # Existing preview usage is retained, not reset or represented as fake membership.
    for job in ['old-mock-1','old-mock-2']:
        ledger.reserve('mock',job);ledger.finish(job)
    assert ledger.state('mock')['radar_remaining_today']==0
    before=state(preview_api,'mock')
    assert before['radar_preview'] and before['radar_unlimited']
    assert before['radar_daily_limit']==before['radar_used_today']==before['radar_remaining_today']==0
    assert not before['active'] and before['analysis_remaining']==0
    assert before['order'] is None and before['expires_at'] is None
    ids=[]
    # Same server clock: only the trusted local test identity skips the cooldown.
    for _ in range(4):
        response=search(preview_api,{'force_refresh':True},owner='mock')
        assert response.status_code==202,response.text
        ids.append(response.json()['id'])
        queued.pop()()
    assert len(set(ids))==4 and len(calls)==4
    assert ledger.state('mock')['radar_used_today']==2
    assert state(preview_api,'mock')['radar_unlimited']
    assert not state(preview_api,'first')['radar_unlimited']
    assert not (settings.data_dir/'payments.sqlite3').exists()


@pytest.mark.parametrize('environment,host,flag',[
    ('production','127.0.0.1',True),('test','127.0.0.1',True),
    ('development','0.0.0.0',True),('development','127.0.0.1',False),
])
def test_mock_identity_never_bypasses_production_or_disabled_preview(preview_api,monkeypatch,environment,host,flag):
    monkeypatch.setattr(settings,'app_env',environment)
    monkeypatch.setattr(settings,'api_host',host)
    monkeypatch.setattr(settings,'radar_local_preview_enabled',flag)
    status=state(preview_api,'mock')
    assert not status['radar_unlimited'] and not status['radar_preview']
    response=search(preview_api,owner='mock')
    assert response.status_code==403
    assert response.json()['detail']=='您还不是会员，没有搜索机会'
    assert not preview_api[2] and not preview_api[3]


def test_client_flags_cannot_grant_unlimited_and_authentication_is_required(preview_api):
    client,_,_,_,_,_=preview_api
    assert client.get('/api/v1/membership').status_code==401
    assert not state(preview_api,'first')['radar_unlimited']
    for body in ({'skip_cooldown':True},{'radar_unlimited':True}):
        assert search(preview_api,body,owner='first').status_code==422
    first=search(preview_api,owner='first')
    assert first.status_code==202
    preview_api[2].pop()()
    # Normal users remain bounded by both the two daily slots and the cooldown.
    assert search(preview_api,{'force_refresh':True},owner='first').status_code==429


def test_unlimited_preview_keeps_pending_dedupe_and_global_worker_capacity(preview_api):
    client,jobs,queued,calls,now,ledger=preview_api
    first=search(preview_api,{'force_refresh':True},owner='mock')
    assert first.status_code==202
    again=search(preview_api,{'force_refresh':True},owner='mock')
    assert again.json()['id']==first.json()['id'] and len(queued)==1
    second=search(preview_api,owner='first')
    assert second.status_code==202
    saturated=search(preview_api,owner='second')
    assert saturated.status_code==429 and '繁忙' in saturated.json()['detail']
    assert len(queued)==2 and not calls
    assert ledger.state('mock')['radar_used_today']==0
    assert ledger.state('second')['radar_used_today']==0
    queued.clear()
