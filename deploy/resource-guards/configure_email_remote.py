"""Receive SMTP settings in memory; store only in root-protected system config."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen

BACKEND = Path('/opt/kandongbaodan/backend')
PYTHON = '/opt/kandongbaodan/venv/bin/python'
CONFIG = Path('/etc/kandongbaodan/disk_alerts.env')
DROPIN = Path('/etc/systemd/system/kandongbaodan.service.d/disk-alerts.conf')
KEYS = {'DISK_ALERT_EMAIL_TO', 'SMTP_HOST', 'SMTP_PORT', 'SMTP_SECURITY',
        'SMTP_USERNAME', 'SMTP_PASSWORD', 'SMTP_FROM'}


def runtime_env():
    pid = subprocess.check_output(['systemctl', 'show', 'kandongbaodan', '-p', 'MainPID', '--value'], text=True).strip()
    if not pid.isdigit() or pid == '0':
        raise RuntimeError('后端未运行')
    return {key.decode(): value.decode() for item in Path('/proc/' + pid + '/environ').read_bytes().split(b'\0')
            if b'=' in item for key, value in [item.split(b'=', 1)]}


def healthy():
    for _ in range(30):
        try:
            with urlopen('http://127.0.0.1:8001/health', timeout=2) as response:
                if json.load(response).get('status') == 'ok':
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError('服务未恢复')


def write(target, value, mode):
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_name(target.name + '.pending')
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as output:
        output.write(value)
    pending.chmod(mode)
    pending.replace(target)


def configure(values):
    if set(values) != KEYS or any(not isinstance(v, str) or any(ord(c) < 32 for c in v) for v in values.values()):
        raise RuntimeError('邮件配置字段不正确')
    if values['SMTP_SECURITY'] not in ('ssl', 'starttls'):
        raise RuntimeError('必须使用加密发信连接')
    if not 1 <= int(values['SMTP_PORT']) <= 65535:
        raise RuntimeError('邮件端口不正确')
    for target in (CONFIG, DROPIN):
        if target.is_symlink():
            raise RuntimeError('配置目标为链接，停止修改')
    if not (BACKEND / 'app/services/disk_email.py').is_file():
        raise RuntimeError('请先运行保护更新命令')
    env = runtime_env()
    # Verify TLS, login and recipient delivery before changing service configuration.
    check = '''
from app.config import settings
from app.services.disk_email import send_disk_email
import shutil
usage=shutil.disk_usage(settings.data_dir)
send_disk_email({'level':'test','used_percent':round(100*(usage.total-usage.free)/usage.total,2),
                 'free_mb':round(usage.free/1048576)},test=True)
'''
    result = subprocess.run([PYTHON, '-c', check], cwd=BACKEND, env={**env, **values},
                            capture_output=True, text=True, timeout=40)
    if result.returncode:
        raise RuntimeError('测试邮件未成功提交，请核对发信服务器、端口和授权码；现有配置未修改')
    backup = Path('/opt/kandongbaodan/backups') / (
        'disk-email-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(mode=0o700)
    previous = {}
    for target in (CONFIG, DROPIN):
        previous[target] = target.read_text() if target.exists() else None
        if target.exists():
            shutil.copy2(target, backup / target.name)
            (backup / target.name).chmod(0o600)
    try:
        content = ''.join(key + '=' + json.dumps(value, ensure_ascii=False) + '\n' for key, value in values.items())
        write(CONFIG, content, 0o600)
        write(DROPIN, '[Service]\nEnvironmentFile=' + str(CONFIG) + '\n', 0o644)
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        healthy()
        effective = runtime_env()
        if any(effective.get(key) != value for key, value in values.items()):
            raise RuntimeError('邮件配置未被正确读取')
        if effective.get('ALIPAY_PRODUCTS_JSON') != env.get('ALIPAY_PRODUCTS_JSON'):
            raise RuntimeError('收款配置意外变化')
    except BaseException:
        for target, original in previous.items():
            if original is None:
                target.unlink(missing_ok=True)
            else:
                write(target, original, 0o600 if target == CONFIG else 0o644)
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        healthy()
        raise RuntimeError('邮件配置未通过验证，已恢复原配置') from None
    print(json.dumps({'status': 'disk email enabled', 'recipient': values['DISK_ALERT_EMAIL_TO'],
                      'backup': str(backup), 'test_email': 'accepted by SMTP server'}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        with open('/run/kdbd-resource-update.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            raw = sys.stdin.buffer.read(20_001)
            if len(raw) > 20_000:
                raise RuntimeError('配置过大')
            configure(json.loads(raw))
    except Exception as exc:
        print('邮件配置停止：' + (str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__), file=sys.stderr)
        sys.exit(1)
