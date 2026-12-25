"""Password-only deployment with visible upload progress and connection checks."""
from pathlib import Path
import hashlib
import json
import shlex
import subprocess
import time


def send_with_progress(command, package):
    total = package.stat().st_size
    sent = 0
    started = None
    last_print = 0
    with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
        try:
            with package.open('rb') as stream:
                while chunk := stream.read(64 * 1024):
                    process.stdin.write(chunk)
                    process.stdin.flush()
                    now = time.monotonic()
                    if started is None:
                        started = now
                        last_print = now
                    sent += len(chunk)
                    if now - last_print >= 1 or sent == total:
                        elapsed = max(now - started, .01)
                        speed = sent / elapsed
                        remaining = max(0, total - sent) / speed
                        print(f'\r上传 {sent / total:6.1%}  '
                              f'{sent / 1048576:.1f}/{total / 1048576:.1f} MB  '
                              f'{speed / 1024:.0f} KB/s  预计剩余 {remaining:.0f} 秒    ',
                              end='', flush=True)
                        last_print = now
            process.stdin.close()
            print('\n文件已发送，正在等待服务器校验、备份并完成安装……', flush=True)
            return process.wait()
        except BrokenPipeError:
            print('\n上传连接中断。', flush=True)
            try:
                process.stdin.close()
            except OSError:
                pass
            return process.wait()
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            try:
                process.stdin.close()
            except OSError:
                pass
            raise SystemExit('\n已停止上传，请确认线上版本后再重试。')


def main():
    folder = Path(__file__).resolve().parent
    release = json.loads((folder / 'package/release.json').read_text())
    assert hashlib.sha256((folder / 'dock_symbols.dart').read_bytes()).hexdigest() == release['symbol_source_sha256'], '图标已修改，请先重新生成网页更新包'
    root = folder.parents[1]
    for name, digest in release.get('managed_sources', {}).items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise SystemExit('图标或界面已变化，请先重新生成网页更新包：' + name)
    known = Path.home() / '.ssh/kdbd_known_hosts'
    if not known.is_file():
        raise SystemExit('找不到已验证的服务器身份记录，请先核对连接设置。')
    print('请在终端输入服务器密码。验证通过后会显示上传进度，完成后自动备份更新网页。', flush=True)
    remote_code = (folder / 'repair_server_mime.py').read_text() + '\n' + (folder / 'install_remote.py').read_text()
    command = ['ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
               '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15',
               '-o', 'ServerAliveCountMax=3', 'root@154.12.85.172',
               'python3 -c ' + shlex.quote(remote_code)]
    code = send_with_progress(command, folder / 'package/web.tar.gz')
    if code:
        raise SystemExit('更新未完成，请发送上面的简短报错，不要发送密码。')
    print('导航及上传图标已更新。请关闭旧标签页并重新打开网站。')


if __name__ == '__main__':
    main()
