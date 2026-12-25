"""Durable, rate-limited disk email delivery, outside HTTP request processing."""
from email.message import EmailMessage
from email.utils import getaddresses
import fcntl
import json
import logging
from pathlib import Path
import smtplib
import ssl
import time

from app.config import settings

logger = logging.getLogger('uvicorn.error.resources')


def _addresses(value):
    if '\r' in value or '\n' in value:
        raise ValueError('Invalid email address')
    addresses = [address for _, address in getaddresses([value])]
    if not addresses or any('@' not in address for address in addresses):
        raise ValueError('Invalid email address')
    return addresses


def email_configured():
    return bool(settings.smtp_host and settings.smtp_from and settings.disk_alert_email_to)


def send_disk_email(snapshot, *, test=False):
    recipients = _addresses(settings.disk_alert_email_to)
    sender = _addresses(settings.smtp_from)
    if len(sender) != 1:
        raise ValueError('One sender is required')
    recovered = snapshot.get('event') == 'recovered'
    subject = '邮件告警配置测试' if test else '磁盘空间恢复' if recovered else '磁盘空间告警'
    message = EmailMessage()
    message['Subject'] = '[看懂保单] ' + subject
    message['From'] = settings.smtp_from
    message['To'] = ', '.join(recipients)
    message.set_content(
        f'{subject}\n磁盘使用率：{snapshot["used_percent"]}%\n'
        f'剩余空间：{snapshot["free_mb"]} MB\n'
        f'状态：{snapshot["level"]}\n'
        f'使用率达到 {settings.disk_warning_used_percent:g}% 时告警；'
        f'达到 {settings.disk_critical_used_percent:g}% 或剩余不足 '
        f'{settings.disk_min_free_mb} MB 时暂停新增上传和处理。\n'
        '此邮件不包含用户文件或保单内容。'
    )
    context = ssl.create_default_context()
    if settings.smtp_security == 'ssl':
        connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port,
                                      timeout=10, context=context)
    elif settings.smtp_security == 'starttls':
        connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
    else:
        raise ValueError('Encrypted SMTP required')
    with connection as client:
        if settings.smtp_security == 'starttls':
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        refused = client.send_message(message, from_addr=sender[0], to_addrs=recipients)
        if refused:
            raise RuntimeError('Recipient refused')


def send_pending_emails():
    if not email_configured():
        return
    directory = Path(settings.data_dir) / 'ops'
    for state in directory.glob('disk-*.json'):
        try:
            with state.with_suffix('.lock').open('a') as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                data = json.loads(state.read_text())
                snapshot = data.get('pending_email')
                now = time.time()
                if not snapshot or now < data.get('email_next_attempt_at', 0):
                    continue
                try:
                    send_disk_email(snapshot)
                except Exception as exc:
                    # SMTP responses can contain credentials/addresses; log type only.
                    logger.warning('disk_email_failed error_type=%s', type(exc).__name__)
                    data['email_next_attempt_at'] = now + 300
                else:
                    data.pop('pending_email', None)
                    data.pop('email_next_attempt_at', None)
                    data['email_sent_at'] = now
                    logger.warning('disk_email_sent level=%s', snapshot['level'])
                pending = state.with_suffix('.pending')
                pending.write_text(json.dumps(data))
                pending.chmod(0o600)
                pending.replace(state)
        except (OSError, ValueError):
            logger.warning('disk_email_state_unavailable')
