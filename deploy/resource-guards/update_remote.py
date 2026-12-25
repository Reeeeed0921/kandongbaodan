"""Read a small JSON package from SSH stdin. Preserve unrelated server edits."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path('/opt/kandongbaodan/backend')
BACKUPS = Path('/opt/kandongbaodan/backups')
PYTHON = '/opt/kandongbaodan/venv/bin/python'
ALLOWED = {'app/config.py', 'app/main.py', 'app/api/policies.py', 'app/api/payments.py',
           'app/parsers/pdf_parser.py', 'app/services/document_parser.py',
           'app/services/policy_storage.py', 'app/services/processing_slots.py',
           'app/services/pdf_limits.py', 'app/services/disk_monitor.py', 'app/services/disk_email.py'}


def apply_changes(current, spec):
    if 'content' in spec:
        if current is not None and current != spec['content']:
            raise RuntimeError('新增模块已存在其他版本，停止覆盖')
        return spec['content']
    if current is None:
        raise RuntimeError('待更新文件不存在')
    for hunk in reversed(spec['hunks']):
        old, new = hunk['old'], hunk['new']
        if current.count(old) == 1:
            current = current.replace(old, new, 1)
        elif hunk.get('previous') and current.count(hunk['previous']) == 1:
            current = current.replace(hunk['previous'], new, 1)
        elif current.count(new) != 1:
            raise RuntimeError('服务器代码与更新上下文不一致，停止覆盖')
    return current


def runtime_env():
    pid = subprocess.check_output(['systemctl', 'show', 'kandongbaodan', '-p', 'MainPID', '--value'], text=True).strip()
    if not pid.isdigit() or pid == '0':
        raise RuntimeError('后端当前没有运行，停止修改')
    result = {}
    for entry in Path('/proc/' + pid + '/environ').read_bytes().split(b'\0'):
        if b'=' in entry:
            key, value = entry.split(b'=', 1)
            result[key.decode()] = value.decode()
    return result


def healthy():
    for _ in range(30):
        try:
            with urlopen('http://127.0.0.1:8001/health', timeout=2) as response:
                if json.load(response).get('status') == 'ok':
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError('后端未恢复健康状态')


def atomic_write(target, content):
    pending = target.with_name(target.name + '.resource-pending')
    if target.exists():
        stat = target.stat()
        pending.write_text(content)
        os.chown(pending, stat.st_uid, stat.st_gid)
        pending.chmod(stat.st_mode & 0o777)
    else:
        stat = target.parent.stat()
        pending.write_text(content)
        os.chown(pending, stat.st_uid, stat.st_gid)
        pending.chmod(0o644)
    pending.replace(target)


SMOKE = '''
import json, pathlib, pymupdf
from app.config import settings
from app.main import app
from app.services.processing_slots import reserve_processing, ProcessingBusy
from app.services.pdf_limits import check_pdf_pages, PdfPageLimitError
assert settings.processing_max_concurrent == 4
assert settings.pdf_max_pages == 80
slots=[]
try:
    for i in range(4): slots.append(reserve_processing(str(i),str(i)))
    try: reserve_processing('extra','extra')
    except ProcessingBusy: pass
    else: raise AssertionError('concurrency limit did not apply')
finally:
    for slot in slots: slot.release()
path=pathlib.Path(settings.data_dir)/'oversize.pdf'
with pymupdf.open() as document:
    for i in range(80): document.new_page()
    document.save(path)
assert check_pdf_pages(path) == 80
path.unlink()
with pymupdf.open() as document:
    for i in range(81): document.new_page()
    document.save(path)
try: check_pdf_pages(path)
except PdfPageLimitError: pass
else: raise AssertionError('page limit did not apply')
print(json.dumps({'concurrency': settings.processing_max_concurrent, 'pdf_max_pages': settings.pdf_max_pages}))
'''


def update(package):
    if package.get('version') != 1 or set(package.get('files', {})) != ALLOWED:
        raise RuntimeError('更新包内容不符合范围')
    env = runtime_env()
    proposed, previous = {}, {}
    for name, spec in package['files'].items():
        target = ROOT / name
        if target.is_symlink():
            raise RuntimeError('目标文件为链接，停止修改')
        previous[name] = target.read_text() if target.exists() else None
        try:
            proposed[name] = apply_changes(previous[name], spec)
        except RuntimeError as exc:
            raise RuntimeError(name + ': ' + str(exc)) from None
    # Exact requested defaults; do not silently override existing operator values.
    expected = {'PROCESSING_MAX_CONCURRENT': '4', 'PDF_MAX_PAGES': '80',
                'DISK_WARNING_USED_PERCENT': '80', 'DISK_CRITICAL_USED_PERCENT': '90',
                'DISK_MIN_FREE_MB': '1024'}
    for key, value in expected.items():
        if key in env and float(env[key]) != float(value):
            raise RuntimeError('服务器已设置不同的 ' + key + '，请先核对')
    with tempfile.TemporaryDirectory(prefix='kdbd-resource-check-') as work:
        stage = Path(work) / 'backend'
        shutil.copytree(ROOT / 'app', stage / 'app', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name, content in proposed.items():
            (stage / name).write_text(content)
        check_env = {**env, 'PYTHONPATH': str(stage), 'APP_ENV': 'test',
                     'DATA_DIR': work + '/data', 'UPLOADS_DIR': work + '/uploads',
                     'PARSED_DIR': work + '/parsed', 'VECTOR_STORE_DIR': work + '/vectors',
                     'SUMMARIES_DIR': work + '/summaries', 'PYTHONDONTWRITEBYTECODE': '1'}
        result = subprocess.run([PYTHON, '-c', SMOKE], cwd=stage, env=check_env,
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            # Keep raw exception output off the terminal: environment may contain secrets.
            raise RuntimeError('候选代码验证失败，线上文件未修改')
    changed = {name: content for name, content in proposed.items() if previous[name] != content}
    if not changed:
        healthy()
        return {'status': 'already installed'}
    backup = BACKUPS / (
        'resource-guards-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(mode=0o700)
    for name in changed:
        if previous[name] is not None:
            saved = backup / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, saved)
            saved.chmod(0o600)
    journal = {'created': [name for name in changed if previous[name] is None],
               'changed': list(changed)}
    (backup / 'manifest.json').write_text(json.dumps(journal))
    print('候选代码验证通过。已备份，正在启用并发、页数和磁盘保护……', flush=True)
    try:
        for name, content in changed.items():
            atomic_write(ROOT / name, content)
        # Prevent stale timestamp/size bytecode from hiding an updated module.
        for cache in (ROOT / 'app').rglob('__pycache__'):
            shutil.rmtree(cache)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        healthy()
        effective = runtime_env()
        query = ('import json; from app.config import settings; print(json.dumps({'
                 '"concurrency":settings.processing_max_concurrent,"pages":settings.pdf_max_pages}))')
        result = subprocess.run([PYTHON, '-c', query], cwd=ROOT, env=effective,
                                capture_output=True, text=True, timeout=15)
        if result.returncode or json.loads(result.stdout) != {'concurrency': 4, 'pages': 80}:
            raise RuntimeError('有效保护参数核验失败')
        if env.get('ALIPAY_PRODUCTS_JSON') != effective.get('ALIPAY_PRODUCTS_JSON'):
            raise RuntimeError('收款配置意外变化')
        if any((ROOT / name).read_text() != content for name, content in proposed.items()):
            raise RuntimeError('更新文件核验失败')
    except BaseException:
        for name in changed:
            if previous[name] is None:
                (ROOT / name).unlink(missing_ok=True)
            else:
                atomic_write(ROOT / name, previous[name])
        for cache in (ROOT / 'app').rglob('__pycache__'):
            shutil.rmtree(cache)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        healthy()
        raise RuntimeError('更新未通过验证，已恢复原代码') from None
    result = {'status': 'resource guards installed', 'backup': str(backup),
              'concurrency': 4, 'per_account': 1, 'pdf_pages': 80,
              'email': 'SMTP configuration required' if not env.get('SMTP_HOST') else 'existing SMTP retained',
              'hashes': {name: hashlib.sha256(content.encode()).hexdigest() for name, content in proposed.items()}}
    (backup / 'result.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    try:
        with open('/run/kdbd-resource-update.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            raw = sys.stdin.buffer.read(500_001)
            if len(raw) > 500_000:
                raise RuntimeError('更新包过大')
            print(json.dumps(update(json.loads(raw)), ensure_ascii=False), flush=True)
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            print('更新停止：' + str(exc), file=sys.stderr)
        else:
            print('更新停止：' + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
