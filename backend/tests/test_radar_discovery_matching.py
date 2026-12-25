"""Private discovery checks use local, disposable contracts and no providers."""
import json
import uuid

import pytest

from app.api import radar
from app.config import Settings
from app.services.radar_discovery_jobs import RadarDiscoveryJobs
from tests.test_radar_api import api_case


QUOTE = '消费者主张重大疾病保险中恶性肿瘤的重大疾病定义与给付条件存在争议，双方仍需核对完整条款。'


def article(**changes):
    return dict(title='重大疾病保险合同定义争议',url='https://example.com/insurance/1',
        content=QUOTE+'\n'+'公开事件背景说明。'*20,evidence_quote=QUOTE,event_type='claim_dispute',
        analysis_status='completed',published_on=None,date_basis='日期未提供') | changes


@pytest.fixture
def linked(api_case):
    case=api_case
    service=case.client.app.dependency_overrides[radar.get_radar_api_service]()
    jobs=RadarDiscoveryJobs(case.store.path,Settings(),submit=lambda _:None)
    case.add_policy('private_policy')
    def save(items,*,second=False,created=100):
        payload={'items':items}
        with jobs.db() as db:
            db.execute('INSERT INTO radar_web_jobs VALUES (?,?,?,?,?,?,?,?)',
                (str(uuid.uuid4()),case.second_id if second else case.first_id,'regulation',90,created,created,
                 'completed',json.dumps(payload,ensure_ascii=False)))
    return case,service,save


def detail(case,**kwargs):
    response=case.client.get('/api/v1/radar/policies/private_policy',headers=case.headers(**kwargs))
    assert response.status_code==200,response.text
    return response.json()


def compare(case):
    response=case.client.post('/api/v1/radar/discovery/match-policies',json={},headers=case.headers())
    assert response.status_code==200,response.text
    return response.json()


def test_cached_sources_become_private_clause_matches_without_publishing_or_providers(linked,monkeypatch):
    case,service,save=linked
    save([article()])
    save([],created=200)  # A later empty search must not erase usable sources.
    assert detail(case)['policy']['discovery_check']['status']=='not_compared'
    assert compare(case)['matched_count']==1
    result=detail(case)
    assert result['policy']['related_event_count']==1
    assert result['policy']['discovery_check']['checked_count']==1
    event=result['discovery_events'][0]
    assert event['policy_id']=='private_policy' and event['source_status']=='unverified'
    assert event['published_on'] is None and event['evidence_quote']==QUOTE
    assert all(c['chunk_id'].startswith('private_policy-') for c in event['clauses'])
    assert result['events']==[] and case.store.list_published_events()==[]
    assert case.retrieval.calls==case.generator.calls==0
    monkeypatch.setattr(service.discovery_matcher,'_compute',lambda *args:pytest.fail('same versions must reuse checks'))
    assert compare(case)['matched_count']==1
    filtered=case.client.get('/api/v1/radar/policies/private_policy?event_type=regulation',headers=case.headers()).json()
    assert filtered['discovery_events']==[] and filtered['policy']['related_event_count']==1


def test_generic_words_and_unrelated_footer_do_not_create_a_match(linked):
    case,_,save=linked
    quote='某保险公司披露行政处罚决定，涉及编制虚假财务报告，后续情况需要继续核实。'
    save([article(title='保险公司行政处罚',evidence_quote=quote,
        content=quote+'\n相关阅读：'+QUOTE+'其他背景说明。'*20,event_type='regulation')])
    assert compare(case)['insufficient_count']==1
    result=detail(case)
    assert result['policy']['discovery_check']['status']=='no_evidence'
    assert result['policy']['related_event_count']==0 and result['discovery_events']==[]


def test_owner_isolation_unready_policy_and_unauthenticated_write(linked):
    case,_,save=linked
    save([article()],second=True)
    assert compare(case)['source_count']==0
    assert case.client.post('/api/v1/radar/discovery/match-policies',json={}).status_code==401
    assert case.client.get('/api/v1/radar/policies/private_policy',headers=case.headers(second=True)).status_code==404
    save([article()])
    case.statuses['private_policy']='uploaded'
    assert compare(case)['checked_policy_count']==0
    assert detail(case)['discovery_events']==[]


def test_source_and_policy_changes_invalidate_saved_checks(linked):
    case,_,save=linked
    save([article()])
    compare(case)
    path=case.chunker.chunks_path('private_policy')
    original=path.read_text()
    path.write_text(original+'\n')
    assert detail(case)['policy']['discovery_check']['status']=='not_compared'
    assert compare(case)['matched_count']==1
    save([article(content=article()['content']+'来源已更新。')],created=300)
    assert detail(case)['discovery_events']==[]
    compare(case)
    (case.storage.policy_dir('private_policy')/'original.pdf').unlink()
    assert case.client.get('/api/v1/radar/policies/private_policy',headers=case.headers()).status_code==404


def test_corrupt_urls_and_broken_evidence_fail_closed(linked):
    case,service,save=linked
    save([None,article(url='file:///etc/passwd'),article()])
    assert compare(case)['source_count']==1
    with service.discovery_matcher.db(write=True) as db:
        db.execute("UPDATE radar_discovery_policy_checks SET clauses_json='[]'")
    result=detail(case)
    assert result['discovery_events']==[] and result['policy']['related_event_count']==0
    assert result['policy']['discovery_check']['matched_count']==0
    assert result['policy']['discovery_check']['failed_count']==1


def test_get_is_read_only_and_does_not_run_checks(linked,monkeypatch):
    case,service,save=linked
    save([article()])
    monkeypatch.setattr(service.discovery_matcher,'compare',lambda *args:pytest.fail('GET cannot compare'))
    monkeypatch.setattr(service.discovery_matcher,'_compute',lambda *args:pytest.fail('GET cannot compute'))
    result=detail(case)
    assert result['discovery_events']==[]
    with service.discovery_matcher.db() as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_discovery_policy_checks'").fetchone() is None


def test_model_keywords_not_in_event_evidence_are_rejected(linked):
    case,_,save=linked
    quote='某保险公司披露行政处罚决定，涉及编制虚假财务报告，后续情况需要继续核实。'
    analysis=dict(summary='仅为公开事件要素',insurance_type='critical_illness',companies=[],products=[],
        disease_terms=[],clause_types=['disease_definition'],dispute_points=[],keywords=['恶性肿瘤'],
        consumer_impact=None,information_basis='unknown')
    save([article(title='保险公司处罚',evidence_quote=quote,content=quote+'相关阅读：'+QUOTE+'背景资料。'*20,analysis=analysis)])
    assert compare(case)['matched_count']==0
    assert detail(case)['discovery_events']==[]


def test_canonical_urls_dedupe_and_a_concurrent_material_change_hides_old_evidence(linked,monkeypatch):
    case,service,save=linked
    save([article(url='https://www.nfra.gov.cn/a?docId=42&itemId=1'),
          article(url='https://big5.nfra.gov.cn/a?docId=42&itemId=2')])
    assert compare(case)['source_count']==1
    matcher=service.discovery_matcher
    snapshot=matcher.snapshot
    calls=[]
    def changed(owner,pid):
        result=snapshot(owner,pid)
        calls.append(pid)
        if result and len(calls)>1:return 'changed-material',result[1]
        return result
    monkeypatch.setattr(matcher,'snapshot',changed)
    check,events=matcher.policy_view(case.first_id,'private_policy')
    assert check['status']=='not_compared' and events==[]
