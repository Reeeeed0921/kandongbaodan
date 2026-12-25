from datetime import datetime, timezone
from types import SimpleNamespace
import json
import sqlite3
import pytest
from fastapi.testclient import TestClient
from app.api.auth import get_auth_store
from app.api.radar import get_discovery_jobs
from app.config import Settings
from app.main import app
from app.services.auth_store import AuthStore
from app.services.radar_discovery_jobs import DiscoveryBusy, DiscoveryRequest, RadarDiscoveryJobs
from app.services.radar_web import UpstreamError


@pytest.fixture
def case(tmp_path):
    queued, calls = [], []
    now = [1_800_000_000.0]
    date = datetime.now(timezone.utc).date().isoformat()
    content = '发布时间：'+date+'\n保险监管发布行政处罚信息公示，具体内容应以来源全文为准。\n'+'完整原文说明。'*200+'\n末尾限定条件保留。'
    class Web:
        def __init__(self, config, budget): self.budget = budget
        def search(self, query, count):
            self.budget.take('search'); calls.append(('search', query))
            return [dict(url='https://www.nfra.gov.cn/a?docId=123&itemId=1'),
                    dict(url='https://big5.nfra.gov.cn/a?docId=123&itemId=2'),
                    dict(url='https://example.org/event', date=None)]
        def fetch(self, url):
            self.budget.take('fetch'); calls.append(('fetch', url))
            return {'title': '测试网页：保险监管公告', 'content': content}
        def close(self): pass
    class Classifier:
        def __init__(self, config, budget): self.budget = budget
        def classify(self, title, text):
            self.budget.take('llm')
            return SimpleNamespace(relevant=True, event_type='regulation', evidence_quote='保险监管发布行政处罚信息公示，具体内容应以来源全文为准。')
        def close(self): pass
    jobs = RadarDiscoveryJobs(tmp_path/'auth.sqlite3', Settings(), submit=queued.append,
                              web_factory=Web, classifier_factory=Classifier, clock=lambda: now[0])
    return jobs, queued, calls, now, content


def test_durable_job_dedupes_double_click_and_has_no_automatic_network(case):
    jobs, queued, calls, _, _ = case
    assert jobs.latest('user', DiscoveryRequest()) is None
    first = jobs.start('user', DiscoveryRequest())
    assert first['status'] == 'running' and not calls
    assert jobs.start('user', DiscoveryRequest())['id'] == first['id']
    assert len(queued) == 1
    queued.pop()()
    done = jobs.get('user', first['id'])
    assert done['status'] == 'completed' and len(done['items']) == 2
    assert done['requests_used'] == {'search': 1, 'fetch': 2, 'llm': 2}
    assert len([c for c in calls if c[0] == 'fetch']) == 2
    assert jobs.start('user', DiscoveryRequest())['cached'] is True
    assert not queued


def test_completed_discovery_invokes_owner_local_matching_once_without_more_provider_requests(case):
    jobs,queued,calls,_,_=case
    owners=[]
    jobs.on_completed=lambda owner: owners.append(owner) or {'checked_count':2}
    job=jobs.start('owner',DiscoveryRequest())
    queued.pop()()
    result=jobs.get('owner',job['id'])
    assert owners==['owner']
    assert result['policy_matching_status']=='completed'
    assert result['policy_matching']=={'checked_count':2}
    assert result['requests_used']=={'search':1,'fetch':2,'llm':2}
    jobs.start('owner',DiscoveryRequest())
    assert owners==['owner']


def test_local_matching_failure_keeps_found_sources_available(case):
    jobs,queued,_,_,_=case
    def failed(owner):raise RuntimeError('private debug text')
    jobs.on_completed=failed
    job=jobs.start('owner',DiscoveryRequest())
    queued.pop()()
    result=jobs.get('owner',job['id'])
    assert result['status']=='completed' and len(result['items'])==2
    assert result['policy_matching_status']=='failed'
    assert 'private debug' not in json.dumps(result)


def test_original_content_and_qualifications_survive_analysis_without_publication(case):
    jobs, queued, calls, _, content = case
    job = jobs.start('u', DiscoveryRequest())
    queued.pop()()
    done = jobs.get('u', job['id'])
    assert all(item['content'] == content for item in done['items'])
    assert all(item['evidence_quote'] in item['content'] for item in done['items'])
    assert done['source_status'] == 'unverified'
    assert all(item['date_basis'] == '原文标注' for item in done['items'])
    with sqlite3.connect(jobs.path) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_events'").fetchone()
    assert 'u' not in calls[0][1].split()  # No user data is sent as a query.


def test_other_account_cannot_read_or_restore_job(case):
    jobs, queued, _, _, _ = case
    job = jobs.start('first', DiscoveryRequest())
    assert jobs.get('second', job['id']) is None
    assert jobs.latest('second', DiscoveryRequest()) is None
    queued.pop()()
    assert jobs.get('second', job['id']) is None


def test_capacity_cooldown_cache_expiry_and_abandoned_worker_recovery(case):
    jobs, queued, _, now, _ = case
    a = jobs.start('a', DiscoveryRequest())
    jobs.start('b', DiscoveryRequest())
    with pytest.raises(DiscoveryBusy): jobs.start('c', DiscoveryRequest())
    queued.pop(0)()
    with pytest.raises(DiscoveryBusy): jobs.start('a', DiscoveryRequest(category='court_case'))
    now[0] += 301
    assert jobs.get('b', jobs.latest('b', DiscoveryRequest())['id'])['status'] == 'failed'
    now[0] += 601
    assert jobs.start('a', DiscoveryRequest())['id'] != a['id']


def test_provider_error_is_sanitized_and_can_be_restored(case):
    jobs, queued, _, _, _ = case
    class Broken:
        def __init__(self, config, budget): pass
        def search(self, query, count): raise UpstreamError('search_http_401')
        def close(self): pass
    jobs.web_factory = Broken
    job = jobs.start('u', DiscoveryRequest())
    queued.pop()()
    result = jobs.get('u', job['id'])
    assert result['status'] == 'failed'
    assert result['errors'] == ['search_http_401']
    assert 'sk-' not in json.dumps(result)


def test_fetch_failure_preserves_other_source_and_failed_analysis_keeps_original(case):
    jobs, queued, _, _, content = case
    original = jobs.web_factory
    class Partial(original):
        def fetch(self, url):
            if 'nfra.gov.cn' in url: raise UpstreamError('fetch_http_404')
            return super().fetch(url)
    class NoAnalysis:
        def __init__(self, config, budget): pass
        def classify(self, title, text): raise UpstreamError('classification_failed')
        def close(self): pass
    jobs.web_factory, jobs.classifier_factory = Partial, NoAnalysis
    job = jobs.start('u', DiscoveryRequest())
    queued.pop()()
    done = jobs.get('u', job['id'])
    assert done['status'] == 'partial_failed'
    assert len(done['items']) == 1
    assert done['items'][0]['content'] == content
    assert done['items'][0]['event_type'] is None


def test_http_auth_owner_validation_and_resume_contract(case):
    jobs, queued, calls, _, _ = case
    auth = AuthStore(jobs.path)
    sessions = []
    for i in range(2):
        phone = f'1380000000{i}'
        auth.reserve_code(phone, '123456', 'test')
        sessions.append(auth.verify_and_create_session(phone, '123456'))
    app.dependency_overrides[get_auth_store] = lambda: auth
    app.dependency_overrides[get_discovery_jobs] = lambda: jobs
    try:
        with TestClient(app) as client:
            prefix = '/api/v1/radar/discovery'
            h = {'Authorization': 'Bearer '+sessions[0][0]}
            h2 = {'Authorization': 'Bearer '+sessions[1][0]}
            assert client.post(prefix, json={}).status_code == 401
            assert client.get(prefix+'/latest', headers=h).json() is None
            assert client.post(prefix, json={'query': 'private arbitrary query'}, headers=h).status_code == 422
            assert client.post(prefix, json={'lookback_days': 999}, headers=h).status_code == 422
            assert client.get(prefix+'/latest?category=unknown', headers=h).status_code == 422
            response = client.post(prefix, json={'category': 'regulation', 'lookback_days': 90}, headers=h)
            assert response.status_code == 202 and not calls
            job_id = response.json()['id']
            assert client.get(prefix+'/'+job_id, headers=h2).status_code == 404
            queued.pop()()
            assert client.get(prefix+'/'+job_id, headers=h).json()['status'] == 'completed'
            assert client.get(prefix+'/latest', headers=h).json()['id'] == job_id
            assert client.post(prefix, json={}, headers=h).json()['cached'] is True
    finally:
        app.dependency_overrides.clear()


def test_favorites_are_user_scoped_and_survive_expired_search(case):
    jobs, queued, _, now, _ = case
    job = jobs.start('owner', DiscoveryRequest())
    queued.pop()()
    item = jobs.get('owner', job['id'])['items'][0]
    with pytest.raises(LookupError):
        jobs.set_favorite('other', job['id'], item['url'], True)
    jobs.set_favorite('owner', job['id'], item['url'], True)
    assert jobs.favorites('owner') == [item]
    assert jobs.favorites('other') == []
    now[0] += 8 * 86400
    jobs.start('owner', DiscoveryRequest())
    assert jobs.get('owner', job['id']) is None
    assert jobs.favorites('owner') == [item]
    jobs.set_favorite('other', '', item['url'], False)
    assert jobs.favorites('owner') == [item]
    jobs.set_favorite('owner', '', item['url'], False)
    assert jobs.favorites('owner') == []
