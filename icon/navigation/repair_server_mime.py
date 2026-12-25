"""Repair nginx's missing WebAssembly MIME mapping, with backup and rollback."""
from pathlib import Path
from datetime import datetime, timezone
import json
import os
import shutil
import subprocess
import time


def content_type(path):
    response = subprocess.check_output([
        'curl', '-fsS', '--max-time', '8', '--noproxy', '*', '-I',
        '--resolve', 'kandong.quest:443:127.0.0.1', 'https://kandong.quest' + path,
    ], text=True)
    for line in response.splitlines():
        if line.lower().startswith('content-type:'):
            return line.split(':', 1)[1].strip().lower().split(';')[0]
    raise RuntimeError('响应缺少 Content-Type: ' + path)


def repair():
    paths = ['/canvaskit/canvaskit.wasm', '/canvaskit/chromium/canvaskit.wasm']
    before = {path: content_type(path) for path in paths}
    if all(value == 'application/wasm' for value in before.values()):
        for wasm in Path('/opt/kandongbaodan/web/canvaskit').rglob('*.wasm'):
            if wasm.is_file() and not wasm.is_symlink():
                os.utime(wasm, None)
        print('绘图引擎文件类型已经正确，无需修改。', flush=True)
        return {'status': 'already correct', 'types': before}
    target = Path('/etc/nginx/conf.d/kdbd-wasm.conf')
    if target.exists():
        expected = '# WebAssembly streaming compilation requires this MIME type.\ntypes { application/wasm wasm; }\n'
        assert target.read_text() == expected, '已有自定义配置，请人工核对后再修改'
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = Path('/opt/kandongbaodan/backups') / ('wasm-mime-' + stamp)
    backup.mkdir(mode=0o700)
    existed = target.exists()
    if existed:
        shutil.copy2(target, backup / 'kdbd-wasm.conf')
    (backup / 'before.json').write_text(json.dumps(before, indent=2))
    (backup / 'nginx-before.txt').write_text(subprocess.check_output(
        ['nginx', '-T'], stderr=subprocess.STDOUT, text=True))
    try:
        target.write_text('# WebAssembly streaming compilation requires this MIME type.\ntypes { application/wasm wasm; }\n')
        target.chmod(0o644)
        subprocess.run(['nginx', '-t'], check=True)
        subprocess.run(['systemctl', 'reload', 'nginx'], check=True)
        for attempt in range(10):
            after = {path: content_type(path) for path in paths}
            if all(value == 'application/wasm' for value in after.values()):
                break
            time.sleep(.5)
        else:
            raise RuntimeError('重载后文件类型仍未正确，正在回滚')
        # Check the added mapping did not replace the existing HTML/JS types.
        assert content_type('/') == 'text/html'
        assert content_type('/flutter_bootstrap.js') in {'application/javascript', 'text/javascript'}
        # A cached response may retain the old MIME even after a 304 reply.
        # Refresh Last-Modified/ETag without changing any engine file contents.
        timestamps = {}
        for wasm in Path('/opt/kandongbaodan/web/canvaskit').rglob('*.wasm'):
            if wasm.is_file() and not wasm.is_symlink():
                stat = wasm.stat()
                timestamps[str(wasm)] = {'atime_ns': stat.st_atime_ns, 'mtime_ns': stat.st_mtime_ns}
                os.utime(wasm, None)
        (backup / 'wasm-timestamps-before.json').write_text(json.dumps(timestamps, indent=2))
    except BaseException:
        if existed:
            shutil.copy2(backup / 'kdbd-wasm.conf', target)
        else:
            target.unlink(missing_ok=True)
        subprocess.run(['nginx', '-t'], check=True)
        subprocess.run(['systemctl', 'reload', 'nginx'], check=True)
        raise
    result = {'status': 'WebAssembly MIME repaired', 'backup': str(backup), 'types': after}
    (backup / 'after.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    print(json.dumps(repair()), flush=True)
