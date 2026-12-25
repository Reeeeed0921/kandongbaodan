"""The local preview can analyze without fabricating a payment or membership."""
from app.api import policies
from app.config import settings
from app.services.policy_ingestion import write_status
from tests.test_analysis_payment import api, upload


def test_free_preview_authorizes_analysis_without_writing_paid_entitlements(api, monkeypatch):
    client, _, service, headers, users, _ = api
    monkeypatch.setattr(settings, 'analysis_payment_required', False)
    runs = []
    def analyze(policy_id):
        runs.append(policy_id)
        write_status(policy_id, 'ready', 'ready')
    monkeypatch.setattr(policies, '_run_ingestion', analyze)
    policy_id = upload(api)
    info = client.get(f'/api/v1/policies/{policy_id}/analysis-payment', headers=headers[0]).json()
    assert info['payment_required'] is False and info['paid'] is False
    assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 200
    assert runs == [policy_id]
    assert client.post(f'/api/v1/policies/{policy_id}/analyze', headers=headers[0]).status_code == 200
    assert runs == [policy_id]
    with service.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM payment_receipts').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM policy_analysis_entitlements').fetchone()[0] == 0
        assert db.execute('SELECT COUNT(*) FROM membership_terms').fetchone()[0] == 0
    member = service.store.membership_state(users[0].id, service.config.app_id, service.config.environment)
    assert not member['active'] and member['analysis_remaining'] == 0
