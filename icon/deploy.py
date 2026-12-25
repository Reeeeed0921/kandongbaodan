"""Run in your own Mac terminal. SSH asks for the server password directly."""
from pathlib import Path
import shlex
import hashlib
import json
import subprocess

folder = Path(__file__).resolve().parent
current = json.loads((folder / 'current.json').read_text())
if hashlib.sha256((folder / 'source/master.png').read_bytes()).hexdigest() != current['master_sha256']:
    raise SystemExit('图标母版已变化，请先双击 icon/生成图标.command，再执行上线更新。')
remote_script = (folder / 'install_remote.py').read_text()
known_hosts = Path.home() / '.ssh' / 'kdbd_known_hosts'
if not known_hosts.is_file():
    raise SystemExit('找不到已验证的服务器身份文件，请先联系维护者核对；未连接或修改服务器。')
command = ['ssh', '-o', 'PubkeyAuthentication=no', '-o',
           'PreferredAuthentications=password', '-o', 'UserKnownHostsFile=' + str(known_hosts),
           '-o', 'StrictHostKeyChecking=yes',
           '-o', 'ConnectTimeout=15', 'root@154.12.85.172',
           'python3 -c ' + shlex.quote(remote_script)]
print('请在终端输入服务器密码。只更新网站图标，自动备份，不修改后端。', flush=True)
result = subprocess.run(command, input=(folder / 'package' / 'icons.tar.gz').read_bytes())
if result.returncode:
    raise SystemExit('更新未完成，请把上面的简短报错发给维护者；不要发送密码。')
print('图标已更新。手机浏览器关闭旧标签页后重新打开网站；旧主屏幕快捷方式可能需要重新添加。')
