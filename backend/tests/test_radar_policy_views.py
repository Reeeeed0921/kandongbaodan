"""Policy-centric Radar is a read-only projection, independent of event availability."""
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from app.api import radar, payments
from app.config import settings
from app.payments.gateway import PaymentError
from app.payments.service import PaymentService
from app.payments.store import PaymentStore
from app.schemas.summary import SummaryFact, SummaryFactStatus, SummaryCitation
from app.services.radar_api import RadarAPIService
from app.services.summary_pipeline import SummaryCacheStore, SummaryPipeline
from tests.test_radar_api import api_case
from tests.test_policy_summary import _sample_result
from tests.test_analysis_payment import FakeGateway


@pytest.fixture
def policy_case(api_case, tmp_path, monkeypatch):
    case=api_case
    service=case.client.app.dependency_overrides[radar.get_radar_api_service]()
    service.summary_cache=SummaryCacheStore(tmp_path/'summaries')
    service.parsed_dir=tmp_path/'parsed'
    monkeypatch.setattr(settings,'analysis_payment_required',False)
    return case,service


def _write_cache(case,service,policy_id):
    result=_sample_result(policy_id)
    def cite(value):
        if isinstance(value,SummaryFact) and value.status==SummaryFactStatus.FOUND:
            value.citation_ids=value.citation_ids or ['E1']
            value.citations=[SummaryCitation(evidence_id=value.citation_ids[0],page_start=1,page_end=1,
                chunk_id=policy_id+'-c00001',text=value.value or '测试条款')]
        elif isinstance(value,BaseModel):
            for item in value.__dict__.values():cite(item)
        elif isinstance(value,list):
            for item in value:cite(item)
    cite(result)
    digest=hashlib.sha256()
    for name in ('parsed.json','chunks.json'):
        path=service.parsed_dir/policy_id/name
        digest.update(name.encode());digest.update(path.read_bytes() if path.exists() else b'missing')
    service.summary_cache.write(policy_id,result,source_fingerprint=digest.hexdigest(),generation_signature='existing-cache')
    return result


def _list(case):
    response=case.client.get('/api/v1/radar/policies',headers=case.headers())
    assert response.status_code==200,response.text
    return response.json()['policies']


def _detail(case,policy_id,*,second=False,suffix=''):
    return case.client.get('/api/v1/radar/policies/'+policy_id+suffix,headers=case.headers(second=second))


def test_all_owned_policy_states_appear_with_no_events_and_safe_metadata(policy_case):
    case,service=policy_case
    for status in ('uploaded','processing','failed','ready'):
        case.add_policy('policy_'+status,status=status)
        case.storage.save_metadata('policy_'+status,[status+'.pdf'],{'name':'测试被保险人','relationship':'本人'})
    case.add_policy('foreign',second=True)
    case.add_policy('deleted')
    (case.storage.policy_dir('deleted')/'original.pdf').unlink()
    rows=_list(case)
    assert {row['policy_id'] for row in rows}=={'policy_'+x for x in ('uploaded','processing','failed','ready')}
    assert all(row['related_event_count']==0 and row['matched_topics']==[] for row in rows)
    assert {row['status'] for row in rows}=={'uploaded','processing','failed','ready'}
    assert all(row['insured_person']=={'name':'测试被保险人','relationship':'本人'} for row in rows)
    assert case.retrieval.calls==case.generator.calls==0
    original=service.status_reader
    service.status_reader=lambda pid:{'status':'failed','stage':'/private/internal/path','error':'private diagnostic secret'}
    row=_list(case)[0]
    assert row['error']=='保单处理失败，请重试' and row['stage'] is None
    assert 'private' not in json.dumps(row)
    service.status_reader=original


def test_current_summary_cache_is_visible_without_generation_and_stale_cache_is_not(policy_case,monkeypatch):
    case,service=policy_case
    case.add_policy('ready_policy')
    expected=_write_cache(case,service,'ready_policy')
    def forbidden(*args,**kwargs):raise AssertionError('GET must never generate a summary')
    monkeypatch.setattr(SummaryPipeline,'generate',forbidden)
    monkeypatch.setattr(SummaryPipeline,'generate_or_get',forbidden)
    before=(case.retrieval.calls,case.generator.calls)
    row=_list(case)[0]
    assert row['summary_status']=='available'
    assert row['product_name']==expected.basic_info.product_name.value
    assert row['insurer']==expected.basic_info.insurer.value and row['insurance_type']=='critical_illness'
    assert row['major_coverages'][0]['title']==expected.major_coverages[0].title
    response=_detail(case,'ready_policy')
    assert response.status_code==200,response.text
    assert response.json()['summary']['policy_id']=='ready_policy'
    assert response.json()['summary']['basic_info']['product_name']['value']==row['product_name']
    assert response.json()['events']==[]
    assert (case.retrieval.calls,case.generator.calls)==before
    (service.parsed_dir/'ready_policy'/'chunks.json').write_text('changed source')
    stale=_detail(case,'ready_policy').json()
    assert stale['summary'] is None and stale['policy']['summary_status']=='unavailable'
    assert stale['policy']['product_name'] is None and stale['policy']['major_coverages']==[]


@pytest.mark.parametrize('change',['missing','corrupt','schema','foreign_identity','invalid_fact'])
def test_unusable_summary_metadata_has_honest_fallback(policy_case,change):
    case,service=policy_case
    case.add_policy('p')
    _write_cache(case,service,'p')
    path=service.summary_cache.path('p')
    if change=='missing':path.unlink()
    elif change=='corrupt':path.write_text('{corrupt')
    else:
        payload=json.loads(path.read_text())
        if change=='schema':payload['schema_version']=-1
        if change=='foreign_identity':payload['summary']['policy_id']='foreign'
        if change=='invalid_fact':payload['summary']['basic_info']['insurer']['citations']=[]
        path.write_text(json.dumps(payload))
    body=_detail(case,'p').json()
    assert body['summary'] is None
    assert body['policy']['summary_status']==('not_generated' if change=='missing' else 'unavailable')
    assert body['policy']['insurer'] is None


def test_policy_details_and_event_evidence_never_mix_another_policy(policy_case):
    case,service=policy_case
    case.add_policy('first_policy')
    case.add_policy('second_policy')
    case.add_policy('other_account',second=True)
    shared=case.event()
    first_match=case.match(shared,'first_policy')
    case.match(shared,'second_policy')
    case.match(shared,'other_account',second=True)
    only_second=case.event(event_type='media_report')
    case.match(only_second,'second_policy')
    hidden=case.event(publish=False)
    case.match(hidden,'first_policy')
    before=(case.retrieval.calls,case.generator.calls)
    body=_detail(case,'first_policy').json()
    assert body['policy']['related_event_count']==1
    assert [event['id'] for event in body['events']]==[shared]
    event=body['events'][0]
    assert [item['policy_id'] for item in event['matched_policies']]==['first_policy']
    clauses=event['matched_policies'][0]['clauses']
    assert {item['evidence_id'] for item in clauses}=={item.evidence_id for item in first_match.evidences}
    assert all('second_policy' not in item['chunk_id'] for item in clauses)
    assert 'other_account' not in json.dumps(body)
    assert _detail(case,'first_policy',suffix='?event_type=media_report').json()['events']==[]
    assert _detail(case,'first_policy',suffix='?event_type=media_report').json()['policy']['related_event_count']==1
    assert _detail(case,'first_policy',suffix='?event_type=invalid').status_code==422
    assert (case.retrieval.calls,case.generator.calls)==before


def test_policy_count_covers_all_matches_beyond_first_feed_page(policy_case):
    case,service=policy_case
    case.add_policy('p')
    for _ in range(23):case.match(case.event(),'p')
    assert len(case.client.get('/api/v1/radar/feed?tab=mine',headers=case.headers()).json()['items'])==20
    assert _list(case)[0]['related_event_count']==23
    detail=_detail(case,'p').json()
    assert len(detail['events'])==23 and detail['policy']['related_event_count']==23


def test_authentication_foreign_missing_deleted_and_invalid_policy_identifiers(policy_case):
    case,service=policy_case
    case.add_policy('mine')
    case.add_policy('foreign',second=True)
    assert case.client.get('/api/v1/radar/policies').status_code==401
    assert case.client.get('/api/v1/radar/policies/mine').status_code==401
    assert _detail(case,'mine',second=True).status_code==404
    assert _detail(case,'foreign').status_code==404
    assert _detail(case,'missing').status_code==404
    assert _detail(case,'invalid.policy').status_code==422
    (case.storage.policy_dir('mine')/'original.pdf').unlink()
    assert _detail(case,'mine').status_code==404
    assert _list(case)==[]


def test_paid_mode_hides_free_preview_cache_until_real_policy_grant(policy_case,tmp_path,monkeypatch):
    case,service=policy_case
    case.add_policy('p')
    case.storage.save_metadata('p',['p.pdf'])  # Marks new uploads as payment required.
    _write_cache(case,service,'p')
    monkeypatch.setattr(settings,'analysis_payment_required',True)
    payment=PaymentService(FakeGateway(),PaymentStore(tmp_path/'payments.sqlite3'))
    monkeypatch.setattr(payments,'_service',lambda:payment)
    service.summary_access=lambda owner,pid:radar._radar_summary_access(owner,pid,case.storage,service.status_reader)
    assert _detail(case,'p').json()['summary'] is None
    assert _list(case)[0]['product_name'] is None
    order,_=payment.create(case.first_id,payment.analysis_sku(),'radar_request_0001',policy_id='p')
    payment.store.apply(order['id'],'isolated-paid-trade','PAID','verified-payment')
    assert _detail(case,'p').json()['summary']['policy_id']=='p'
    assert _list(case)[0]['product_name'] is not None
    payment.gateway.config=replace(payment.config,environment='production')
    assert _detail(case,'p').json()['summary'] is None


def test_member_balance_does_not_reveal_preview_cache_or_spend_credits_on_get(policy_case,tmp_path,monkeypatch):
    case,service=policy_case
    case.add_policy('p')
    case.storage.save_metadata('p',['p.pdf'])
    _write_cache(case,service,'p')
    monkeypatch.setattr(settings,'analysis_payment_required',True)
    monkeypatch.setenv('ALIPAY_PRODUCTS_JSON','{}')
    payment=PaymentService(FakeGateway(),PaymentStore(tmp_path/'payments.sqlite3'))
    monkeypatch.setattr(payments,'_service',lambda:payment)
    service.summary_access=lambda owner,pid:radar._radar_summary_access(owner,pid,case.storage,service.status_reader)
    order,_=payment.create(case.first_id,payment.membership_sku(),'radar_member_0001')
    payment.store.apply(order['id'],'isolated-member-trade','PAID','verified-member-payment')
    app_id,environment=payment.config.app_id,payment.config.environment
    assert payment.store.membership_state(case.first_id,app_id,environment)['analysis_remaining']==3
    assert _detail(case,'p').json()['summary'] is None
    assert payment.store.membership_state(case.first_id,app_id,environment)['analysis_remaining']==3
    assert payment.store.analysis_access(case.first_id,'p',app_id,environment,consume=True)
    assert _detail(case,'p').json()['summary']['policy_id']=='p'
    assert payment.store.membership_state(case.first_id,app_id,environment)['analysis_remaining']==2
    payment.store.clock=lambda:2_000_000_000
    assert _detail(case,'p').json()['summary']['policy_id']=='p'  # Existing policy rights survive expiry.
