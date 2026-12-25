import json
import uuid
import pytest

from app.schemas.answer import PolicyAskResponse
from app.schemas.claim import ClaimVerificationResponse
from app.services.exchange_evidence_display import enrich_exchange_evidence


PERIOD = '本合同的保险期间与主险合同相同，保险期间在保险单上载明。'
PAYMENT = '本合同保险费的交费方式和交费期间由您与我们约定，并在保险单上载明。'


def write_source(folder, pid):
    path=folder/pid
    path.mkdir(parents=True)
    pages=['条款目录\n1.2 保险期间\n2.1 责任免除',
        '1.2 保险期间\n'+PERIOD+'\n2.1 责任免除\n故意行为除外。',
        '3.1 保险费的支付\n'+PAYMENT+'\n3.2 宽限期\n宽限期60日。']
    parsed={'policy_id':pid,'page_count':3,'total_characters':sum(map(len,pages)),
        'needs_ocr':False,'pages':[{'page_number':i+1,'text':text,'character_count':len(text),'has_text':True} for i,text in enumerate(pages)]}
    chunks={'policy_id':pid,'chunk_count':2,'chunk_size':1000,'chunk_overlap':0,
        'chunks':[{'chunk_id':cid,'text':pages[page-1],'page_start':page,'page_end':page,'character_count':len(pages[page-1])}
            for cid,page in [('period',2),('payment',3)]]}
    for name,data in [('parsed',parsed),('chunks',chunks)]:
        (path/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
    return path


def response(pid):
    return PolicyAskResponse(policy_id=pid,query='每年多少钱、保险期间多久？',
        answer=f'关于交费：{PAYMENT}[E1]；关于保险期间：{PERIOD}[E2]',
        insufficient_evidence=False,citations=[
            {'evidence_id':'E1','chunk_id':'payment','page_start':3,'page_end':3},
            {'evidence_id':'E2','chunk_id':'period','page_start':2,'page_end':2}])


def test_answer_citations_expand_their_own_clauses_without_rewriting_response(tmp_path):
    pid=str(uuid.uuid4());path=write_source(tmp_path,pid)
    original=response(pid);before=original.model_dump_json()
    files={p:p.read_bytes() for p in path.iterdir()}
    view=enrich_exchange_evidence(original,tmp_path)
    assert original.model_dump_json()==before
    assert all(p.read_bytes()==data for p,data in files.items())
    payment,period=view.citations
    assert [(c.evidence_id,c.chunk_id,c.page_start,c.page_end) for c in view.citations]==[
        ('E1','payment',3,3),('E2','period',2,2)]
    assert payment.source_status==period.source_status=='located'
    assert len(period.source_passages)==1
    assert period.source_passages[0].text=='1.2 保险期间\n'+PERIOD
    assert '责任免除' not in period.source_passages[0].text
    assert '宽限期' not in payment.source_passages[0].text
    assert payment.source_passages[0].text.endswith(PAYMENT)


def test_claim_projection_has_complete_source_and_preserves_verdict(tmp_path):
    pid=str(uuid.uuid4());write_source(tmp_path,pid)
    claim=ClaimVerificationResponse(policy_id=pid,claim='期间与主险相同',
        claim_type='other',verdict='supported',explanation=PERIOD+'[E2]',
        citations=[{'evidence_id':'E2','chunk_id':'period','page_start':2,'page_end':2,'text':PERIOD}])
    view=enrich_exchange_evidence(claim,tmp_path)
    assert view.verdict==claim.verdict and view.explanation==claim.explanation
    assert view.citations[0].source_status=='located'
    assert view.citations[0].source_passages[0].text.endswith(PERIOD)


@pytest.mark.parametrize('mismatch',['page','chunk','parsed_owner','chunks_owner'])
def test_bad_current_provenance_never_displays_another_source(tmp_path,mismatch):
    pid=str(uuid.uuid4());path=write_source(tmp_path,pid);answer=response(pid)
    if mismatch=='page':answer.citations[0].page_start=1
    elif mismatch=='chunk':answer.citations[0].chunk_id='other-policy-chunk'
    else:
        file=path/('parsed.json' if mismatch=='parsed_owner' else 'chunks.json')
        data=json.loads(file.read_text(encoding='utf-8'));data['policy_id']='another-policy'
        file.write_text(json.dumps(data),encoding='utf-8')
    citation=enrich_exchange_evidence(answer,tmp_path).citations[0]
    assert citation.source_status=='unlocated'
    assert not citation.source_passages and not citation.text


def test_paraphrase_without_literal_anchor_expands_source_with_uncertainty(tmp_path):
    pid=str(uuid.uuid4());write_source(tmp_path,pid);answer=response(pid)
    answer.answer='具体交费需要查看个人保险单[E1]。'
    citation=enrich_exchange_evidence(answer,tmp_path).citations[0]
    assert citation.source_status in {'partial','page_context'}
    assert '未自动确认本句' in citation.source_note
    assert any(PAYMENT in p.text for p in citation.source_passages)


def test_history_api_projects_sources_without_overwriting_persisted_answers(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from app.api.auth import get_auth_store
    from app.api.policies import settings
    from app.main import app
    from app.services.auth_store import AuthStore
    from app.services.policy_history import PolicyHistoryStore
    auth=AuthStore(tmp_path/'auth.sqlite3');token,user=auth.create_mock_session()
    pid=str(uuid.uuid4());auth.bind_policy(pid,user.id)
    parsed=tmp_path/'parsed';write_source(parsed,pid)
    history=PolicyHistoryStore(auth.path);history.save(user.id,response(pid))
    before=history.list_page(user.id,pid).model_dump_json()
    monkeypatch.setattr(settings,'parsed_dir',parsed)
    monkeypatch.setattr(settings,'auth_mock_enabled',True)
    monkeypatch.setattr(settings,'app_env','test')
    previous=dict(app.dependency_overrides)
    app.dependency_overrides[get_auth_store]=lambda:auth
    try:
        with TestClient(app) as client:
            data=client.get(f'/api/v1/policies/{pid}/history',headers={'Authorization':f'Bearer {token}'}).json()
        citation=data['items'][0]['response']['citations'][1]
        assert citation['source_status']=='located'
        assert citation['source_passages'][0]['text'].endswith(PERIOD)
        assert history.list_page(user.id,pid).model_dump_json()==before
    finally:
        app.dependency_overrides.clear();app.dependency_overrides.update(previous)
