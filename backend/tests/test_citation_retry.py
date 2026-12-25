import json
from unittest.mock import Mock
import pytest
from app.llm.deepseek_provider import DeepSeekAnswerGenerator
from app.llm.claim_deepseek import DeepSeekClaimVerificationGenerator
from app.llm.base import RAGGenerationError
from app.schemas.evidence import EvidenceItem, EvidencePack

def pack():
    return EvidencePack(policy_id='p',query='q',evidence_count=1,evidences=[
        EvidenceItem(evidence_id='E1',chunk_id='c',policy_id='p',page_start=1,page_end=2,
            text='第二条 等待期90日。第四条 原位癌除外。',retrieval_rank=1,rerank_rank=1)])

def test_answer_retry_explains_exact_allowlist_without_reassigning_invalid_id():
    g=object.__new__(DeepSeekAnswerGenerator);g._max_retries=1
    g._call_api=Mock(side_effect=[json.dumps({'answer':'原位癌除外[E2]','citation_ids':['E2']}),
        json.dumps({'answer':'原位癌除外[E1]','citation_ids':['E1']})])
    result=g.generate('q',pack())
    assert result.citations[0].evidence_id=='E1'
    first,second=[call.args[1] for call in g._call_api.call_args_list]
    assert '唯一合法证据编号列表：["E1"]' in first
    assert '上次输出未通过结构校验' in second

def test_nonexistent_id_is_still_rejected_after_retry():
    g=object.__new__(DeepSeekAnswerGenerator);g._max_retries=1
    g._call_api=Mock(return_value=json.dumps({'answer':'原位癌除外[E2]','citation_ids':['E2']}))
    with pytest.raises(RAGGenerationError):g.generate('q',pack())


def test_missing_personal_details_keep_valid_contract_rule_citations():
    g=object.__new__(DeepSeekAnswerGenerator)
    result,ok=g._validate_and_build(json.dumps({'answer':'规则见条款[E1]，个人金额需补保险单。',
        'citation_ids':['E1'],'insufficient_evidence':True}),pack())
    assert ok and result.insufficient_evidence
    assert result.citations[0].evidence_id=='E1'


@pytest.mark.parametrize('answer,cids',[('有条款[E1]，但缺个人保险单。',[]),
    ('错误正文编号[E9]。',['E1'])])
def test_body_citations_must_resolve_even_for_incomplete_answers(answer,cids):
    g=object.__new__(DeepSeekAnswerGenerator)
    _,ok=g._validate_and_build(json.dumps({'answer':answer,'citation_ids':cids,
        'insufficient_evidence':True}),pack())
    assert not ok


def test_truly_missing_evidence_still_allows_empty_citations():
    g=object.__new__(DeepSeekAnswerGenerator)
    result,ok=g._validate_and_build(json.dumps({'answer':'当前未找到依据。','citation_ids':[],
        'insufficient_evidence':True}),pack())
    assert ok and result.insufficient_evidence and not result.citations

def test_claim_uses_exact_allowlist_and_retains_verdict_validation():
    g=object.__new__(DeepSeekClaimVerificationGenerator);g._max_retries=1;g._retry_count=0
    invalid={'claim_type':'coverage','verdict':'contradicted','reason_codes':['exclusion'],
        'explanation':'原位癌除外','conditions':[],'citation_ids':['E2']}
    valid={**invalid,'citation_ids':['E1']}
    g._call_api=Mock(side_effect=[json.dumps(invalid),json.dumps(valid)])
    result=g.verify('原位癌一定赔',pack())
    assert result.citation_ids==['E1']
    assert '上次输出未通过结构校验' in g._call_api.call_args_list[1].args[1]
