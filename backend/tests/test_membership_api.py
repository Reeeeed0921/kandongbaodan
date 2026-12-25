"""Membership checkout and work authorization through actual HTTP routes."""
from dataclasses import replace
import pytest

from app.api import membership, radar, policies
from app.config import settings
from app.services.policy_ingestion import write_status
from app.services.radar_discovery_jobs import DiscoveryRequest
from app.services.radar_web import UpstreamError
from tests.test_analysis_payment import api, upload, paid_event, checkout
from tests.test_radar_discovery_jobs import case


@pytest.fixture
def member_api(api, case, monkeypatch):
    client, storage, service, headers, users, app = api
    jobs, queued, calls, now, _ = case
    service.store.clock = lambda: now[0]
    monkeypatch.setattr(settings, 'membership_required', True)
    monkeypatch.setenv('ALIPAY_MEMBERSHIP_SKU', 'membership_month')
    app.include_router(membership.router, prefix='/api/v1')
    app.include_router(radar.router, prefix='/api/v1')
    app.dependency_overrides[radar.get_discovery_jobs] = lambda: jobs
    return api, jobs, queued, calls, now


def buy(context):
    api, *_ = context
    client, _, service, headers, _, _ = api
    response = client.post('/api/v1/membership/payment', headers=headers[0],
                           json={'idempotency_key': 'member_request_0001'})
    assert response.status_code == 200, response.text
    order = response.json()['order']
    assert order['amount'] == '0.02' and order['policy_id'] is None
    assert not state(context)['active']
    assert service.notify(paid_event(order))
    return order


def state(context):
    api, *_ = context
    return api[0].get('/api/v1/membership', headers=api[3][0]).json()


def test_mobile_membership_checkout_does_not_grant_before_payment(member_api, monkeypatch):
    monkeypatch.setenv('ALIPAY_MOBILE_WEB_ENABLED', 'true')
    api, *_ = member_api
    client, _, service, headers, _, _ = api
    response = client.post('/api/v1/membership/payment',
        json={'idempotency_key': 'mobile_member_request'},
        headers={**headers[0], 'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Mobile'})
    assert response.status_code == 200
    order = service.store.get(response.json()['order']['id'])
    assert order['checkout_channel'] == 'mobile' and order['status'] == 'PENDING_PAYMENT'
    assert not state(member_api)['active']


def test_checkout_never_grants_until_verified_and_is_account_scoped(member_api):
    api, *_ = member_api
    client, _, service, headers, _, _ = api
    assert client.get('/api/v1/membership').status_code == 401
    assert state(member_api)['amount'] == '0.02'
    assert not state(member_api)['active']
    assert client.post('/api/v1/membership/payment', headers=headers[0],
        json={'idempotency_key': 'member_request_0001', 'amount': '0.01'}).status_code == 422
    order = buy(member_api)
    first = state(member_api)
    assert first['active'] and first['analysis_remaining'] == 3
    assert first['radar_remaining_today'] == 2
    assert service.notify(paid_event(order))
    assert state(member_api)['expires_at'] == first['expires_at']
    assert not client.get('/api/v1/membership', headers=headers[1]).json()['active']
    assert client.get('/api/v1/payments/orders/'+order['id'], headers=headers[1]).status_code == 404
    assert client.post('/api/v1/membership/payment', headers=headers[0],
        json={'idempotency_key': 'member_request_0002'}).status_code == 409


def test_member_analysis_spends_at_start_and_retry_does_not_repeat(member_api, monkeypatch):
    api, *_ = member_api
    client, _, _, headers, _, _ = api
    buy(member_api)
    ids = [upload(api) for _ in range(4)]
    for policy_id in ids:
        assert not client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()['payment_required']
    assert state(member_api)['analysis_remaining'] == 3
    monkeypatch.setattr(policies, '_run_ingestion',
                        lambda policy_id: write_status(policy_id, 'failed', 'parse', 'test failure'))
    for index, policy_id in enumerate(ids[:3]):
        assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 200
        assert state(member_api)['analysis_remaining'] == 2-index
    assert client.post(f'/api/v1/policies/{ids[0]}/retry', headers=headers[0]).status_code == 200
    assert state(member_api)['analysis_remaining'] == 0
    assert client.post(f'/api/v1/policies/{ids[3]}/analyze', headers=headers[0]).status_code == 402
    assert client.get(f'/api/v1/policies/{ids[3]}/analysis-payment', headers=headers[0]).json()['payment_required']


def test_already_paid_policy_does_not_spend_membership_and_member_cannot_be_charged_again(member_api, monkeypatch):
    api, *_ = member_api
    client, _, service, headers, _, _ = api
    policy_id = upload(api)
    order = checkout(api, policy_id)
    service.notify(paid_event(order))
    buy(member_api)
    monkeypatch.setattr(policies, '_run_ingestion',
                        lambda policy_id: write_status(policy_id, 'failed', 'parse', 'test failure'))
    assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 200
    assert state(member_api)['analysis_remaining'] == 3
    fresh = upload(api)
    assert client.post(f'/api/v1/policies/{fresh}/analysis-payment', headers=headers[0],
        json={'idempotency_key': 'must_not_charge_0001'}).status_code == 409


def test_nonmember_and_expired_rejected_before_web_or_worker(member_api):
    api, _, queued, calls, now = member_api
    client, _, _, headers, _, _ = api
    response = client.post('/api/v1/radar/discovery', json={}, headers=headers[0])
    assert response.status_code == 403
    assert response.json()['detail'] == '您还不是会员，没有搜索机会'
    assert queued == [] and calls == []
    buy(member_api)
    now[0] += 30*86400
    assert client.post('/api/v1/radar/discovery', json={}, headers=headers[0]).status_code == 403
    assert queued == [] and calls == []


def test_first_search_cache_and_force_refresh_share_two_daily_slots(member_api):
    api, jobs, queued, calls, now = member_api
    client, _, _, headers, _, _ = api
    buy(member_api)
    url = '/api/v1/radar/discovery'
    search = lambda body: client.post(url, json=body, headers=headers[0])
    first = search({}).json()
    assert state(member_api)['radar_used_today'] == 1
    assert search({}).json()['id'] == first['id']
    assert len(queued) == 1
    queued.pop()()
    assert search({}).json()['cached']
    assert state(member_api)['radar_used_today'] == 1
    now[0] += 31
    fresh = search({'force_refresh': True})
    assert fresh.status_code == 202 and fresh.json()['id'] != first['id']
    queued.pop()()
    assert state(member_api)['radar_remaining_today'] == 0
    now[0] += 31
    assert search({'force_refresh': True}).status_code == 429
    assert search({}).json()['cached']
    assert client.get(url+'/'+first['id'], headers=headers[0]).status_code == 200
    now[0] += 86400
    assert state(member_api)['radar_remaining_today'] == 2


def test_failed_or_abandoned_search_returns_reserved_slot(member_api):
    api, jobs, queued, _, now = member_api
    client, _, _, headers, _, _ = api
    buy(member_api)
    url = '/api/v1/radar/discovery'
    class Broken:
        def __init__(self, *args):
            raise UpstreamError('missing_search_api_key')
    jobs.web_factory = Broken
    failed = client.post(url, json={}, headers=headers[0]).json()
    queued.pop()()
    assert client.get(url+'/'+failed['id'], headers=headers[0]).json()['status'] == 'failed'
    assert state(member_api)['radar_remaining_today'] == 2
    now[0] += 31
    stale = client.post(url, json={}, headers=headers[0]).json()
    assert state(member_api)['radar_remaining_today'] == 1
    now[0] += 301
    assert client.get(url+'/'+stale['id'], headers=headers[0]).json()['status'] == 'failed'
    assert state(member_api)['radar_remaining_today'] == 2


def test_production_without_catalog_does_not_use_sandbox_price(member_api):
    api, *_ = member_api
    service = api[2]
    service.gateway.config = replace(service.config, environment='production')
    info = state(member_api)
    assert info['amount'] is None and not info['available']
    assert api[0].post('/api/v1/membership/payment', headers=api[3][0],
        json={'idempotency_key': 'production_request_0001'}).status_code == 409
