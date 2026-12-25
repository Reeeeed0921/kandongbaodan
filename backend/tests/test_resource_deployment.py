"""Exercise the exact server patcher in a temporary server tree."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / 'deploy/resource-guards'


def remote_module():
    spec = importlib.util.spec_from_file_location('resource_remote_test', DEPLOY / 'update_remote.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def package():
    return json.loads((DEPLOY / 'package.json').read_text())


def test_context_patch_is_idempotent_and_preserves_server_payment_variant():
    remote = remote_module()
    for name, spec in package()['files'].items():
        baseline = ROOT / '.local/resource-guards-backup-20261125' / name
        old = baseline.read_text() if 'hunks' in spec else None
        updated = remote.apply_changes(old, spec)
        assert updated == (ROOT / 'backend' / name).read_text()
        assert remote.apply_changes(updated, spec) == updated
    name = 'app/api/policies.py'
    old = (ROOT / '.local/resource-guards-backup-20261125' / name).read_text()
    # This is the independently deployed server's existing payment channel behavior.
    old = old.replace('PaymentError, checkout_channel', 'PaymentError')
    old = old.replace('response: Response, request: Request,', 'response: Response,')
    old = old.replace(
        ",\n                                      checkout_channel=checkout_channel(request.headers.get('user-agent', '')))", ')')
    updated = remote.apply_changes(old, package()['files'][name])
    assert 'def create_analysis_payment' in updated
    assert 'checkout_channel' not in updated
    assert 'require_processing_slot' in updated
    with pytest.raises(RuntimeError):
        remote.apply_changes('unrelated newer version', package()['files'][name])
    config = 'app/config.py'
    previous_config = (ROOT / 'backend' / config).read_text().replace(
        'pdf_max_pages: int = Field(default=80,', 'pdf_max_pages: int = Field(default=200,')
    assert remote.apply_changes(previous_config, package()['files'][config]) == (ROOT / 'backend' / config).read_text()


@pytest.mark.parametrize('fail_restart', [False, True])
def test_server_install_and_rollback_use_candidate_smoke(tmp_path, monkeypatch, fail_restart):
    remote = remote_module()
    server = tmp_path / 'backend'
    shutil.copytree(ROOT / 'backend/app', server / 'app', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    payload = package()
    previous = {}
    for name, spec in payload['files'].items():
        path = server / name
        baseline = ROOT / '.local/resource-guards-backup-20261125' / name
        if 'hunks' in spec:
            path.write_text(baseline.read_text())
            previous[name] = path.read_text()
        else:
            path.unlink()
            previous[name] = None
    backups = tmp_path / 'backups'
    backups.mkdir()
    monkeypatch.setattr(remote, 'ROOT', server)
    monkeypatch.setattr(remote, 'BACKUPS', backups)
    monkeypatch.setattr(remote, 'PYTHON', sys.executable)
    env = {'PATH': os.defpath, 'APP_ENV': 'test', 'DATA_DIR': str(tmp_path / 'data'),
           'ALIPAY_PRODUCTS_JSON': '{}', 'PYTHONDONTWRITEBYTECODE': '1'}
    monkeypatch.setattr(remote, 'runtime_env', lambda: env)
    health_checks = []
    monkeypatch.setattr(remote, 'healthy', lambda: health_checks.append(True))
    run = subprocess.run
    restarts = []

    def wrapped(args, **kwargs):
        if args[0] == 'systemctl':
            restarts.append(args)
            if fail_restart and len(restarts) == 1:
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 0)
        return run(args, **kwargs)

    monkeypatch.setattr(remote.subprocess, 'run', wrapped)
    if fail_restart:
        with pytest.raises(RuntimeError, match='已恢复原代码'):
            remote.update(payload)
        for name, original in previous.items():
            path = server / name
            assert (path.read_text() if path.exists() else None) == original
        assert len(restarts) == 2
    else:
        assert remote.update(payload)['status'] == 'resource guards installed'
        assert remote.update(payload)['status'] == 'already installed'
        assert len(restarts) == 1
        for name in previous:
            assert (server / name).read_text() == (ROOT / 'backend' / name).read_text()
    assert health_checks
    backup = next(backups.iterdir())
    assert backup.stat().st_mode & 0o777 == 0o700
    assert (backup / 'manifest.json').is_file()
