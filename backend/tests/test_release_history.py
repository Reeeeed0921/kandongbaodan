import uuid
import pytest
from fastapi.testclient import TestClient
from app.api.auth import get_auth_store
from app.main import app
from app.schemas.answer import PolicyAskResponse
from app.schemas.claim import ClaimVerificationResponse
from app.services.auth_store import AuthStore
from app.services.policy_history import PolicyHistoryStore, HistoryPolicyNotFound

@pytest.fixture
def history_case(tmp_path):
    auth=AuthStore(tmp_path/'auth.sqlite3')
    token,user=auth.create_mock_session()
    policy_id=str(uuid.uuid4())
    auth.bind_policy(policy_id,user.id)
    history=PolicyHistoryStore(auth.path)
    return auth,token,user,policy_id,history

def answer(policy_id, question='等待期多久'):
    return PolicyAskResponse(policy_id=policy_id,query=question,answer='当前证据不足',insufficient_evidence=True,citations=[])

def test_persisted_ask_and_claim_survive_reopen_and_page(history_case):
    auth,_,user,pid,history=history_case
    ids=[history.save(user.id,answer(pid,str(i))) for i in range(3)]
    claim=ClaimVerificationResponse(policy_id=pid,claim='没有等待期',claim_type='waiting_period',verdict='not_found',explanation='未找到依据',conditions=[],citations=[])
    newest=history.save(user.id,claim)
    reopened=PolicyHistoryStore(auth.path)
    page=reopened.list_page(user.id,pid,limit=2)
    assert [x.id for x in page.items]==[newest,ids[-1]]
    assert page.items[0].response.verdict=='not_found'
    older=reopened.list_page(user.id,pid,limit=2,before_id=page.next_before_id)
    assert [x.id for x in older.items]==[ids[1],ids[0]]
    assert older.next_before_id is None

def test_history_rejects_other_user_and_cascades_on_delete(history_case):
    auth,_,user,pid,history=history_case
    history.save(user.id,answer(pid))
    with pytest.raises(HistoryPolicyNotFound):history.list_page('other-user',pid)
    with pytest.raises(HistoryPolicyNotFound):history.save('other-user',answer(pid))
    auth.unbind_policy(pid,user.id)
    with history._connect() as db:
        assert db.execute('SELECT count(*) FROM policy_exchanges').fetchone()[0]==0
    with pytest.raises(HistoryPolicyNotFound):history.save(user.id,answer(pid))

def test_history_api_auth_ownership_and_cached_read(history_case,monkeypatch):
    from app.api.auth import settings
    monkeypatch.setattr(settings,'auth_mock_enabled',True)
    monkeypatch.setattr(settings,'app_env','test')
    auth,token,user,pid,history=history_case
    history.save(user.id,answer(pid))
    previous=dict(app.dependency_overrides)
    app.dependency_overrides[get_auth_store]=lambda:auth
    try:
        with TestClient(app) as client:
            assert client.get(f'/api/v1/policies/{pid}/history').status_code==401
            headers={'Authorization':f'Bearer {token}'}
            result=client.get(f'/api/v1/policies/{pid}/history',headers=headers)
            assert result.status_code==200
            assert result.json()['items'][0]['response']['answer']=='当前证据不足'
            assert 'no-store' in result.headers['cache-control']
            assert client.get(f'/api/v1/policies/{uuid.uuid4()}/history',headers=headers).status_code==404
            assert client.get(f'/api/v1/policies/{pid}/history?before_id=0',headers=headers).status_code==422
    finally:
        app.dependency_overrides.clear();app.dependency_overrides.update(previous)
