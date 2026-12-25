import json
import time
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app.llm.summary_base import SummaryGenerationError
from app.services.summary_grounding import split_list_quote_at_footnote, original_excerpt
from app.services.summary_pipeline import SummaryPipeline, SummaryCacheStore
from app.vector_store.milvus_store import MilvusStore
from tests.test_policy_summary import _gen, _pack, _full_json, _FakeGenerator, _FakeRetrieval, _reranked


def test_field_repair_preserves_valid_fields_and_uses_strict_validation(monkeypatch):
    initial=_full_json()
    initial['major_exclusions'][0]['evidence_quotes'][0]['quote']='不属于原文'
    second=deepcopy(_full_json())
    second['basic_info']['product_name']['value']='不应改写的其他字段'
    calls=[]
    gen=_gen()
    def call(context):
        calls.append(context)
        return json.dumps(initial if len(calls)==1 else second)
    monkeypatch.setattr(gen,'_call_api',call)
    result=gen.generate('p',_pack())
    assert result.basic_info.product_name.value=='v'
    assert result.major_exclusions[0].citations[0].excerpt=='证据1'
    assert len(calls)==2


def test_patch_cannot_change_unrequested_field_or_drop_an_exclusion():
    initial=_full_json()
    initial['major_exclusions']*=9
    initial['major_exclusions'][-1]['evidence_quotes'][0]['quote']='错误摘录'
    gen=_gen()
    target={'major_exclusions[8]':('major_exclusions',8)}
    dropped=_full_json()
    assert gen._apply_repairs(json.dumps(initial),json.dumps(dropped),target) is None
    invalid={'corrections':[{'path':'payment.premium','value':{}}]}
    assert gen._apply_repairs(json.dumps(initial),json.dumps(invalid),target) is None


def test_patch_payload_can_correct_only_the_failed_field(monkeypatch):
    bad=_full_json()
    bad['attention_items'][0]['evidence_quotes'][0]['quote']='不是原文'
    correction={'corrections':[{'path':'attention_items[0]','value':_full_json()['attention_items'][0]}]}
    replies=iter([json.dumps(bad),json.dumps(correction)])
    gen=_gen();monkeypatch.setattr(gen,'_call_api',lambda _:next(replies))
    assert gen.generate('p',_pack()).attention_items[0].citations


def test_only_exact_numbered_footnote_gap_can_be_split():
    first='1.合同条款中的第一个终止事项应保留完整原文；2.合同条款中的第二个终止事项应保留完整原文；'
    last='3.合同条款中的第三个终止事项也必须保持完整内容和适用条件。'
    note='31周岁指按有效身份证件中记载的出生日期计算的年龄，自出生之日起为零周岁，每经过一年增加一岁。'
    source='前言'+first+note+last+'其他内容'
    spans=split_list_quote_at_footnote(source,first+last)
    assert spans==[first,last]
    assert all(original_excerpt(source,x)==x for x in spans)
    assert split_list_quote_at_footnote(source,(first+last).replace('第一个','第十个')) is None
    assert split_list_quote_at_footnote('前言'+first+'但是以下情况不适用，不能在摘录中删去限制条件。'+last,first+last) is None


def test_exact_quote_with_wrong_nearby_chunk_label_is_corrected_without_retry(monkeypatch):
    raw = _full_json()
    raw['attention_items'][0]['citation_ids'] = ['E2']
    raw['attention_items'][0]['evidence_quotes'] = [{'evidence_id': 'E2', 'quote': '证据1'}]
    gen = _gen()
    calls = []
    def call(_):
        calls.append(True)
        return json.dumps(raw)
    monkeypatch.setattr(gen, '_call_api', call)
    result = gen.generate('p', _pack())
    assert len(calls) == 1
    assert result.attention_items[0].citation_ids == ['E1']
    assert result.attention_items[0].citations[0].excerpt == '证据1'


def test_exact_remapping_preserves_other_quotes_and_unrelated_fields():
    raw = _full_json()
    original = deepcopy(raw)
    item = raw['major_exclusions'][0]
    item['citation_ids'] = ['E2']
    item['evidence_quotes'] = [{'evidence_id': 'E2', 'quote': '证据1'},
                               {'evidence_id': 'E2', 'quote': '证据2'}]
    corrected = json.loads(_gen()._normalize_quote_sources(json.dumps(raw), _pack()))
    assert corrected['basic_info'] == original['basic_info']
    assert corrected['major_exclusions'][0]['citation_ids'] == ['E2', 'E1']
    assert corrected['major_exclusions'][0]['evidence_quotes'] == [
        {'evidence_id': 'E1', 'quote': '证据1'}, {'evidence_id': 'E2', 'quote': '证据2'}]


@pytest.mark.parametrize('eid,quote', [('E2', '证据1。'), ('E999', '证据1'), ('E2', '证据1证据2')])
def test_remapping_does_not_accept_changed_text_unknown_ids_or_stitched_quotes(eid, quote):
    raw = _full_json()
    item = raw['attention_items'][0]
    item['citation_ids'] = [eid]
    item['evidence_quotes'] = [{'evidence_id': eid, 'quote': quote}]
    gen = _gen()
    corrected = gen._normalize_quote_sources(json.dumps(raw), _pack())
    assert not gen._validate_and_build(corrected, 'p', _pack())[1]


def test_remapping_cannot_use_another_policy_or_hide_unrelated_invalid_citations():
    raw = _full_json()
    item = raw['attention_items'][0]
    item['citation_ids'] = ['E2', 'E999']
    item['evidence_quotes'] = [{'evidence_id': 'E2', 'quote': '证据1'},
                               {'evidence_id': 'E3', 'quote': '证据3'}]
    gen = _gen()
    corrected = json.loads(gen._normalize_quote_sources(json.dumps(raw), _pack()))
    assert 'E999' in corrected['attention_items'][0]['citation_ids']
    assert 'E3' not in corrected['attention_items'][0]['citation_ids']
    assert not gen._validate_and_build(json.dumps(corrected), 'p', _pack())[1]
    other_pack = _pack()
    other_pack.evidences[0].policy_id = 'other-policy'
    corrected = json.loads(gen._normalize_quote_sources(json.dumps(raw), other_pack))
    assert corrected['attention_items'][0]['evidence_quotes'][0]['evidence_id'] == 'E2'


def test_repair_feedback_supplies_exact_source_options_without_relaxing_validation():
    pack = _pack()
    pack.evidences[0].text = '在合同效力中止期间，我们不承担保险责任。您可以申请恢复合同效力。'
    raw = _full_json()
    item = raw['attention_items'][0]
    item['citation_ids'] = ['E1']
    item['evidence_quotes'] = [{'evidence_id': 'E1', 'quote': '3.3在合同效力中止期间，我们不承担保险责任。'}]
    gen = _gen()
    feedback = gen._validation_feedback(json.dumps(raw), pack)
    assert '可核对的原文选项' in feedback
    options = gen._exact_quote_options(item['evidence_quotes'][0]['quote'], pack, 'original.pdf')
    assert options
    assert all(original_excerpt(pack.evidences[0].text, option['quote']) for option in options)
    # Reading aids must not make the original fabricated section number pass.
    assert not gen._validate_and_build(json.dumps(raw), 'p', pack)[1]


def test_repair_options_never_include_other_policy_or_source_file():
    pack = _pack()
    for evidence in pack.evidences:
        evidence.text = '同一段足够长的保险责任条款原文，只允许从当前保单引用。'
    pack.evidences[1].policy_id = 'other-policy'
    pack.evidences[2].source_file = 'other.pdf'
    options = _gen()._exact_quote_options('足够长的保险责任条款原文，只允许从当前保单引用。', pack, 'original.pdf')
    assert {option['evidence_id'] for option in options} == {'E1'}


def test_concurrent_summary_requests_generate_once(tmp_path):
    class Slow(_FakeGenerator):
        def generate(self,*args):
            time.sleep(.1)
            return super().generate(*args)
    gen=Slow();cache=SummaryCacheStore(tmp_path/'cache')
    def run():
        pipe=SummaryPipeline(_FakeRetrieval(_reranked(1)),gen,cache,parsed_dir=tmp_path/'source',require_source=False)
        return pipe.generate_or_get('P')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:run(),range(2)))
    assert gen.calls==1
    assert sorted(r[3] for r in results)==[False,True]


def test_local_vector_client_does_not_ping_idle_connection(monkeypatch,tmp_path):
    import pymilvus
    captured={}
    client=SimpleNamespace()
    def make(**kwargs):
        captured.update(kwargs);return client
    monkeypatch.setattr(pymilvus,'MilvusClient',make)
    store=MilvusStore(uri=str(tmp_path/'local.db'))
    monkeypatch.setattr(store,'ensure_collection',lambda:None)
    assert store.client is client
    assert captured['grpc_options']['grpc.keepalive_permit_without_calls'] is False
    assert captured['grpc_options']['grpc.keepalive_time_ms']>=60000
