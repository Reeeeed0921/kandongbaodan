"""Disk warnings and write admission; read-only and deletion routes keep working."""
import asyncio
import fcntl
import hashlib
import json
import logging
from pathlib import Path
import shutil
import time

from fastapi import HTTPException
from app.config import settings

logger = logging.getLogger('uvicorn.error.resources')


class DiskSpaceLow(HTTPException):
    def __init__(self):
        super().__init__(503, '存储空间暂不足，请稍后再试', headers={'Retry-After': '60'})


def existing_parent(path):
    path = Path(path)
    while not path.exists():
        if path.parent == path:
            raise OSError('No filesystem available')
        path = path.parent
    return path


def _record(snapshot, device):
    # A private state file deduplicates messages across threads and workers.
    directory = Path(settings.data_dir) / 'ops'
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = hashlib.sha256(str(device).encode()).hexdigest()[:20]
        state = directory / ('disk-' + key + '.json')
        lock = directory / ('disk-' + key + '.lock')
        with lock.open('a') as handle:
            lock.chmod(0o600)
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            previous = {}
            if state.is_file():
                try:
                    previous = json.loads(state.read_text())
                except (ValueError, OSError):
                    pass
            changed = previous.get('level') != snapshot['level']
            due = snapshot['checked_at'] - previous.get('last_alert_at', 0) >= settings.disk_alert_repeat_seconds
            last_alert = previous.get('last_alert_at', 0)
            if snapshot['level'] != 'healthy' and (changed or due):
                logger.warning(json.dumps({'event': 'disk_space_alert', **snapshot}))
                last_alert = snapshot['checked_at']
            elif changed and previous.get('level') not in (None, 'healthy'):
                logger.warning(json.dumps({'event': 'disk_space_recovered', **snapshot}))
            output = {**snapshot, 'last_alert_at': last_alert}
            for field in ('pending_email', 'email_next_attempt_at', 'email_sent_at'):
                if field in previous:
                    output[field] = previous[field]
            if (snapshot['level'] != 'healthy' and (changed or due)) or (
                    changed and previous.get('level') not in (None, 'healthy')):
                output['pending_email'] = {
                    'event': 'recovered' if snapshot['level'] == 'healthy' else 'alert',
                    **snapshot,
                }
            pending = state.with_suffix('.pending')
            pending.write_text(json.dumps(output))
            pending.chmod(0o600)
            pending.replace(state)
    except OSError:
        # Disk exhaustion must not hide the warning just because state cannot save.
        if snapshot['level'] != 'healthy':
            logger.warning(json.dumps({'event': 'disk_space_alert_state_unavailable', **snapshot}))


def inspect_disk(path, reserve_bytes=0):
    mount = existing_parent(path)
    usage = shutil.disk_usage(mount)
    projected_free = usage.free - reserve_bytes
    used_percent = 100 * (usage.total - usage.free) / usage.total
    level = 'healthy'
    if used_percent >= settings.disk_warning_used_percent:
        level = 'warning'
    if used_percent >= settings.disk_critical_used_percent or usage.free < settings.disk_min_free_mb * 1024 * 1024:
        level = 'critical'
    snapshot = {'level': level, 'used_percent': round(used_percent, 2),
                'free_mb': round(usage.free / 1048576), 'checked_at': time.time(),
                'admission_blocked': (
                    100 * (usage.total - projected_free) / usage.total >= settings.disk_critical_used_percent
                    or projected_free < settings.disk_min_free_mb * 1024 * 1024)}
    _record(snapshot, mount.stat().st_dev)
    return snapshot


def require_disk_space(path, reserve_bytes=0):
    if inspect_disk(path, reserve_bytes)['admission_blocked']:
        raise DiskSpaceLow()


def check_disks():
    seen = set()
    for path in [settings.data_dir, settings.uploads_dir, settings.parsed_dir,
                 settings.vector_store_dir, settings.summaries_dir]:
        try:
            device = existing_parent(path).stat().st_dev
            if device not in seen:
                inspect_disk(path)
                seen.add(device)
        except OSError:
            logger.warning('disk_space_check_failed')


async def disk_monitor_loop():
    while True:
        try:
            await asyncio.to_thread(check_disks)
            from app.services.disk_email import send_pending_emails
            await asyncio.to_thread(send_pending_emails)
        except Exception:
            logger.warning('disk_space_monitor_failed')
        await asyncio.sleep(settings.disk_check_interval_seconds)
