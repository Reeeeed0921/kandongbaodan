"""All API clients share .env while explicit process overrides keep priority."""
from app import config


def test_dotenv_reaches_both_getenv_clients_and_settings(tmp_path, monkeypatch):
    values = {
        'DEEPSEEK_API_KEY': 'synthetic-main',
        'DEEPSEEK_SEARCH_API_KEY': 'synthetic-search',
        'DEEPSEEK_FETCH_API_KEY': 'synthetic-fetch',
        'SILICONFLOW_API_KEY': 'synthetic-rerank',
        'ALIPAY_ADMIN_TOKEN': 'synthetic-payment-admin',
    }
    for name in values:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, 'BASE_DIR', tmp_path)
    (tmp_path / '.env').write_text('\n'.join(f'{name}={value}' for name, value in values.items()))
    config._load_local_environment()
    import os
    assert all(os.environ[name] == value for name, value in values.items())
    settings = config.Settings(_env_file=None)
    assert settings.deepseek_search_api_key.get_secret_value() == 'synthetic-search'
    assert settings.deepseek_fetch_api_key.get_secret_value() == 'synthetic-fetch'


def test_explicit_empty_and_exported_process_values_are_not_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'BASE_DIR', tmp_path)
    monkeypatch.setenv('DEEPSEEK_API_KEY', '')
    monkeypatch.setenv('DEEPSEEK_SEARCH_API_KEY', 'synthetic-terminal-key')
    (tmp_path / '.env').write_text('DEEPSEEK_API_KEY=synthetic-file-key\nDEEPSEEK_SEARCH_API_KEY=synthetic-file-search\n')
    config._load_local_environment()
    import os
    assert os.environ['DEEPSEEK_API_KEY'] == ''
    assert os.environ['DEEPSEEK_SEARCH_API_KEY'] == 'synthetic-terminal-key'
