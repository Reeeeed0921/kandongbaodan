"""Run in a Mac terminal: fix the server MIME mapping without uploading the app."""
from pathlib import Path
import shlex
import subprocess

folder = Path(__file__).resolve().parent
known = Path.home() / '.ssh/kdbd_known_hosts'
if not known.is_file():
    raise SystemExit('未找到已验证的服务器身份记录，请先核对。')
script = (folder / 'navigation/repair_server_mime.py').read_text()
print('请输入服务器密码。只修正网页绘图引擎的文件类型，自动备份并检查，无需上传网页包。', flush=True)
command = ['ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
           '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
           '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
           'root@154.12.85.172', 'python3 -c ' + shlex.quote(script)]
result = subprocess.run(command)
if result.returncode:
    raise SystemExit('修复未完成，请把上面的简短报错发来，不要发送密码。')
print('绘图引擎文件类型已验证正确。请关闭旧网页，再重新打开 https://kandong.quest 。')
