"""Regression cases from the 2026-10-26 review. No live model or vector service."""
import json
from copy import deepcopy

import pytest

from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.schemas.summary import SummaryFact, SummaryFactStatus, validate_fact
from app.services.summary_pipeline import SummaryCacheStore, SummaryPipeline, SummaryRetrievalError
from tests.test_policy_summary import _FakeGenerator, _FakeRetrieval, _full_json, _gen, _pack, _reranked


def parse(data, pack=None):
    return _gen()._validate_and_build(json.dumps(data, ensure_ascii=False), "p", pack or _pack())


def test_all_nine_exclusions_and_six_attentions_survive():
    data = _full_json()
    data['major_exclusions'] = [dict(deepcopy(data['major_exclusions'][0]), title=f'免责{i}') for i in range(1, 10)]
    data['attention_items'] *= 6
    result, ok = parse(data)
    assert ok
    assert [i.title for i in result.major_exclusions] == [f'免责{i}' for i in range(1, 10)]
    assert len(result.attention_items) == 6


def test_invalid_ninth_exclusion_cannot_disappear_silently():
    data = _full_json()
    data['major_exclusions'] *= 8
    data['major_exclusions'].append({'title': '第9项', 'summary': '无证据', 'citation_ids': []})
    assert not parse(data)[1]


@pytest.mark.parametrize('quote', ['证据99', '证据1……其他文本', '宽限期……6\n犹豫期……2'])
def test_invented_or_directory_quote_rejected(quote):
    data = _full_json()
    data['major_exclusions'][0]['evidence_quotes'][0]['quote'] = quote
    assert not parse(data)[1]


def test_directory_cannot_support_fact_even_when_quote_is_real():
    data, pack = _full_json(), _pack()
    text = '条款目录\n宽限期……6\n保险责任……3'
    pack.evidences[1].text = text
    data['coverage_periods']['grace_period'] = {
        'status': 'found', 'value': '60日', 'explanation': '', 'citation_ids': ['E2'],
        'evidence_quotes': [{'evidence_id': 'E2', 'quote': text}],
    }
    assert not parse(data, pack)[1]


def test_whitespace_match_preserves_original_source_text():
    data, pack = _full_json(), _pack()
    text = '自约定支付日的次日零时起\n60 日为宽限期。'
    pack.evidences[1].text = text
    data['coverage_periods']['grace_period'] = {
        'status': 'found', 'value': '60日', 'explanation': '自约定支付日的次日零时起算。',
        'citation_ids': ['E2'], 'evidence_quotes': [{'evidence_id': 'E2', 'quote': text.replace('\n', '').replace(' ', '')}],
    }
    result, ok = parse(data, pack)
    assert ok
    assert result.coverage_periods.grace_period.citations[0].excerpt == text
    assert result.coverage_periods.grace_period.citations[0].page_start == 2


def test_wrong_duration_rejected():
    data, pack = _full_json(), _pack()
    pack.evidences[1].text = '自约定支付日的次日零时起60日为宽限期。'
    data['coverage_periods']['grace_period'] = {
        'status': 'found', 'value': '30日', 'explanation': '', 'citation_ids': ['E2'],
        'evidence_quotes': [{'evidence_id': 'E2', 'quote': pack.evidences[1].text}],
    }
    assert not parse(data, pack)[1]


def test_agreement_start_cannot_be_replaced_with_determination_start():
    data, pack = _full_json(), _pack()
    text = '对属于保险责任的，我们在与申请人达成豁免保险费的协议后10日内履行豁免保险费义务。'
    pack.evidences[1].text = text
    item = data['attention_items'][0]
    item.update(explanation='核定后10日内履行豁免义务', citation_ids=['E2'],
                evidence_quotes=[{'evidence_id': 'E2', 'quote': text}])
    assert not parse(data, pack)[1]
    item['explanation'] = text
    assert parse(data, pack)[1]


def test_cross_policy_pack_rejected():
    pack = _pack()
    pack.evidences[0].policy_id = 'another-policy'
    assert not parse(_full_json(), pack)[1]


@pytest.mark.parametrize('status', ['missing_material', 'check_failed', 'unclear', 'conflict'])
def test_unverified_states_cannot_hold_a_confirmed_value(status):
    assert validate_fact(SummaryFact(status=status, value='10000元', explanation='待核对'))


def test_roles_remain_separate_and_unconfirmed_names_are_null():
    result, ok = parse(_full_json())
    assert ok
    assert result.roles.rider_insured.status == SummaryFactStatus.MISSING_MATERIAL
    assert result.roles.rider_insured.value is None
    assert '个人保险单' in result.roles.waived_contracts.explanation


def save_chunks(tmp_path, texts):
    folder = tmp_path / 'P'
    folder.mkdir(exist_ok=True)
    document = ChunkedDocument(
        policy_id='P', chunk_count=len(texts), chunk_size=800, chunk_overlap=100,
        chunks=[DocumentChunk(chunk_id=f'c{i+1}', text=text, character_count=len(text),
                              page_start=i+1, page_end=i+1) for i, text in enumerate(texts)],
    )
    (folder / 'chunks.json').write_text(document.model_dump_json())
    return document


def test_local_scan_recovers_grace_clause_and_continuation_when_search_only_finds_toc(tmp_path):
    texts = ['条款目录\n3.2 宽限期……6\n3.3 效力中止……6',
             '3.2 宽限期\n除另有约定外，分期支付保险费且已交首期保险费，自约定支付日次日零时起60日为宽限期。',
             '宽限期内发生的保险事故，我们仍承担保险责任。期满仍未支付，自期满次日零时效力中止。']
    save_chunks(tmp_path, texts)
    hit = _reranked(1)[0].model_copy(update={'text': texts[0]})
    pipe = SummaryPipeline(_FakeRetrieval([hit]), _FakeGenerator(), parsed_dir=tmp_path, require_source=False)
    pipe.generate('P')
    pool = pipe.last_pool
    assert {e.chunk_id for e in pool.evidences} == {'c2', 'c3'}
    grace_ids = pipe.last_topic_hits['grace_period']
    assert len(grace_ids) == 2
    assert all(e.evidence_id in grace_ids for e in pool.evidences)
    assert '60日' in pool.evidences[0].text
    assert pool.evidences[0].page_start == 2


def test_duplicate_hits_still_record_topic_membership(tmp_path):
    pipe = SummaryPipeline(_FakeRetrieval(_reranked(1)), _FakeGenerator(), parsed_dir=tmp_path, require_source=False)
    pipe.generate('P')
    assert all(ids == ['E1'] for ids in pipe.last_topic_hits.values())


def test_retrieval_failure_never_generates_or_overwrites_report(tmp_path):
    class Broken:
        def retrieve_reranked(self, *args, **kwargs):
            raise RuntimeError('network failure')
    gen = _FakeGenerator()
    cache = SummaryCacheStore(tmp_path / 'cache')
    pipe = SummaryPipeline(Broken(), gen, cache, parsed_dir=tmp_path / 'parsed', require_source=False)
    with pytest.raises(SummaryRetrievalError):
        pipe.generate_or_get('P')
    assert gen.calls == 0
    assert not cache.path('P').exists()


@pytest.mark.parametrize('change', ['text', 'page', 'policy'])
def test_stale_or_cross_policy_index_rejected(tmp_path, change):
    save_chunks(tmp_path, ['宽限期60日。'])
    hit = _reranked(1)[0].model_copy(update={'text': '宽限期60日。'})
    if change == 'text':
        hit.text = '宽限期30日。'
    elif change == 'page':
        hit.page_start = hit.page_end = 99
    else:
        hit.policy_id = 'OTHER'
    pipe = SummaryPipeline(_FakeRetrieval([hit]), _FakeGenerator(), parsed_dir=tmp_path, require_source=False)
    with pytest.raises(SummaryRetrievalError):
        pipe.generate('P')


def test_source_change_refreshes_cache_and_retains_previous_report(tmp_path):
    parsed = tmp_path / 'parsed'; parsed.mkdir()
    gen = _FakeGenerator()
    cache = SummaryCacheStore(tmp_path / 'cache')
    pipe = SummaryPipeline(_FakeRetrieval(_reranked(1)), gen, cache, parsed_dir=parsed, require_source=False)
    assert not pipe.generate_or_get('P')[3]
    first = cache.path('P').read_bytes()
    assert pipe.generate_or_get('P')[3]
    folder = parsed / 'P'; folder.mkdir()
    (folder / 'parsed.json').write_text('{"revision": 2}')
    assert not pipe.generate_or_get('P')[3]
    assert gen.calls == 2
    history = list((tmp_path / 'cache/history/P').glob('*.json'))
    assert len(history) == 1 and history[0].read_bytes() == first
    assert cache.read('P').evidence_pool is not None
    cache.delete('P')
    assert not (tmp_path / 'cache/history/P').exists()


def test_generator_version_change_refreshes_cache(tmp_path):
    gen = _FakeGenerator(); gen.cache_signature = 'first'
    pipe = SummaryPipeline(_FakeRetrieval(_reranked(1)), gen, SummaryCacheStore(tmp_path / 'cache'), parsed_dir=tmp_path, require_source=False)
    pipe.generate_or_get('P')
    gen.cache_signature = 'second'
    assert not pipe.generate_or_get('P')[3]
    assert gen.calls == 2


def test_source_change_during_generation_is_not_cached(tmp_path):
    parsed = tmp_path / 'parsed'; (parsed / 'P').mkdir(parents=True)
    class Changing(_FakeGenerator):
        def generate(self, policy_id, pack):
            (parsed / 'P/parsed.json').write_text('{"changed":true}')
            return super().generate(policy_id, pack)
    cache = SummaryCacheStore(tmp_path / 'cache')
    pipe = SummaryPipeline(_FakeRetrieval(_reranked(1)), Changing(), cache, parsed_dir=parsed, require_source=False)
    with pytest.raises(SummaryRetrievalError):
        pipe.generate_or_get('P')
    assert not cache.path('P').exists()


def test_api_reports_check_failure_as_retryable_not_missing_content(tmp_path, monkeypatch):
    import uuid
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.test_policy_summary import _override
    from app.api.auth import get_auth_store
    from app.services.auth_store import AuthStore
    from app.config import settings
    store = AuthStore(tmp_path / 'auth.sqlite3')
    token, user = store.create_mock_session()
    policy_id = str(uuid.uuid4())
    store.bind_policy(policy_id, user.id)
    monkeypatch.setattr(settings, 'app_env', 'test')
    monkeypatch.setattr(settings, 'auth_mock_enabled', True)
    app.dependency_overrides[get_auth_store] = lambda: store
    class FailedPipeline:
        def generate_or_get(self, policy_id):
            raise SummaryRetrievalError('private backend diagnostic')
    clear = _override(app, pipeline=FailedPipeline(), storage_exists=True)
    try:
        response = TestClient(app).get(f'/api/v1/policies/{policy_id}/summary', headers={'Authorization': f'Bearer {token}'})
        assert response.status_code == 503
        assert '检查未完成' in response.json()['detail']
        assert 'private' not in response.text
    finally:
        clear()
        app.dependency_overrides.pop(get_auth_store, None)


def test_production_requires_local_source_before_generation(tmp_path):
    gen = _FakeGenerator()
    pipe = SummaryPipeline(_FakeRetrieval(_reranked(1)), gen, parsed_dir=tmp_path)
    with pytest.raises(SummaryRetrievalError, match='缺少已解析'):
        pipe.generate('P')
    assert gen.calls == 0


def test_truncated_model_output_is_never_accepted(monkeypatch):
    from types import SimpleNamespace
    import app.llm.summary_deepseek as module
    captured = {}
    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(
            finish_reason='length', message=SimpleNamespace(content=json.dumps(_full_json()))
        )])
    monkeypatch.setattr(module, 'OpenAI', lambda **kwargs: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    gen = module.DeepSeekSummaryGenerator(api_key='fake-key', max_retries=0)
    with pytest.raises(module.SummaryGenerationError):
        gen.generate('p', _pack())
    assert captured['max_tokens'] == 16384
    assert gen.llm_call_count == 1


def test_explicit_exception_is_preserved_as_original_condition():
    data, pack = _full_json(), _pack()
    text = '除另有约定外，分期支付保险费的，支付首期保险费后，自约定支付日的次日零时起60日为宽限期。'
    pack.evidences[1].text = text
    data['coverage_periods']['grace_period'] = {
        'status': 'found', 'value': '60日', 'explanation': '自约定支付日的次日零时起算。',
        'citation_ids': ['E2'], 'evidence_quotes': [{'evidence_id': 'E2', 'quote': text}],
    }
    result, ok = parse(data, pack)
    assert ok
    assert text in result.coverage_periods.grace_period.explanation


def test_exception_from_another_period_is_not_applied_to_current_claim():
    from app.schemas.summary import SummaryCitation
    from app.services.summary_grounding import temporal_qualifier_clauses
    citation = SummaryCitation(evidence_id='E1', page_start=1, page_end=1, chunk_id='c1', text='',
        excerpt='除另有约定外，宽限期为60日。犹豫期为20日。')
    assert temporal_qualifier_clauses('犹豫期20日', [citation]) == ['犹豫期为20日。']


def test_mixed_directory_and_body_chunk_keeps_real_clauses(tmp_path):
    from app.services.summary_grounding import is_directory, is_directory_only
    toc = '条款目录\n宽限期……6\n保险责任……2\n'
    body = '1.1\n保险责任\n' + '被保险人身故，免予收取约定合同剩余各期保险费。' * 6
    assert is_directory(toc + body)
    assert not is_directory_only(toc + body)
    assert is_directory_only(toc)
    save_chunks(tmp_path, [toc + body])
    pipe = SummaryPipeline(_FakeRetrieval([]), _FakeGenerator(), parsed_dir=tmp_path)
    assert pipe._build_pool('P').evidences[0].text == toc + body


def test_footnote_digits_cannot_be_removed_from_quotes():
    from app.services.summary_grounding import original_excerpt
    text = '经医院\n1确诊，确诊日\n4起豁免保险费。'
    assert original_excerpt(text, '经医院确诊，确诊日起豁免保险费。') is None
    assert original_excerpt(text, '经医院1确诊，确诊日4起豁免保险费。') == text


def test_retry_receives_invalid_field_locations(monkeypatch):
    gen = _gen()
    gen._max_retries = 1
    invalid = _full_json()
    invalid['major_exclusions'][0]['evidence_quotes'][0]['quote'] = '不属于原文'
    contexts = []
    def call(context):
        contexts.append(context)
        return json.dumps(invalid if len(contexts) == 1 else _full_json())
    monkeypatch.setattr(gen, '_call_api', call)
    result = gen.generate('p', _pack())
    assert result.major_exclusions
    assert 'major_exclusions[0]' in contexts[1]
    assert '脚注编号' in contexts[1]
    assert json.dumps(invalid) in contexts[1]


def test_retry_reports_json_error_position():
    feedback = _gen()._validation_feedback('{"value": "unterminated}', _pack())
    assert 'JSON语法错误' in feedback
    assert '第1行' in feedback


def test_rider_cannot_be_main_insured_when_source_requires_main_policyholder():
    data, pack = _full_json(), _pack()
    text = '主险合同的投保人与被保险人不为同一人，该投保人可以投保本合同，且作为本合同的被保险人。'
    pack.evidences[1].text = text
    item = {'status': 'found', 'value': '即主险合同被保险人，或符合投保对象规定的主险投保人',
            'explanation': '以保险单为准', 'citation_ids': ['E2'],
            'evidence_quotes': [{'evidence_id': 'E2', 'quote': text}]}
    data['roles']['rider_insured'] = item
    result, ok = parse(data, pack)
    assert ok
    assert result.roles.rider_insured.value == '按投保对象约定，由主险投保人作为本附加险被保险人'
    assert text in result.roles.rider_insured.explanation
    assert '具体人员姓名需核对保险单' in result.roles.rider_insured.explanation
    data['roles']['main_insured'] = dict(item, explanation='本附加合同以主险合同被保险人为被保险人')
    result, ok = parse(data, pack)
    assert ok
    assert '本附加合同以主险合同被保险人为被保险人' not in result.roles.main_insured.explanation
    item['value'] = '主险合同的投保人（须与主险被保险人不是同一人）'
    assert parse(data, pack)[1]


def test_required_materials_preserved_with_determination_deadline():
    from app.schemas.summary import SummaryCitation
    from app.services.summary_grounding import temporal_qualifier_clauses
    text = '我们收到申请书及申请所需证明和资料后，将在5日内作出核定。'
    citation = SummaryCitation(evidence_id='E1', page_start=1, page_end=1, chunk_id='c1', text=text, excerpt=text)
    assert temporal_qualifier_clauses('收到申请后5日内核定。', [citation]) == [text]
    from app.services.summary_grounding import temporal_claim_supported
    assert not temporal_claim_supported('收到申请后5日内核定。', [citation])
    assert temporal_claim_supported('收到申请书及所需证明和资料后5日内核定。', [citation])
