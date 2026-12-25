"""Password-only small radar update; verify unchanged files before reuse."""
from pathlib import Path
import hashlib
import importlib.util
import json
import shlex

folder = Path(__file__).resolve().parent / 'navigation'
root = folder.parents[1]
release = json.loads((folder / 'package/radar-fix.json').read_text())
for name, expected in release['managed_sources'].items():
    if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
        raise SystemExit('本地界面已有新修改，请先重新生成雷达修复包。')
known = Path.home() / '.ssh/kdbd_known_hosts'
assert known.is_file(), '找不到已核对的服务器身份记录'
spec = importlib.util.spec_from_file_location('radar_progress', folder / 'deploy.py')
progress = importlib.util.module_from_spec(spec)
spec.loader.exec_module(progress)
remote_code = (folder / 'repair_server_mime.py').read_text() + '\n' + (folder / 'install_remote.py').read_text()
command = ['ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
           '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
           '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
           'root@154.12.85.172', 'python3 -c ' + shlex.quote(remote_code)]
print('请输入服务器密码。上传雷达小补丁，自动核对已有文件并备份。', flush=True)
code = progress.send_with_progress(command, folder / 'package/radar-fix.tar.gz')
if code:
    raise SystemExit('更新未完成，请发送报错，不要发送密码。')
print('雷达图标补丁已安装，请重新打开网页。')
