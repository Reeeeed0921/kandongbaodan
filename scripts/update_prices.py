"""Run in a Mac terminal; only SSH handles the server password."""
from pathlib import Path
import shlex
import subprocess

root = Path(__file__).resolve().parents[1]
known = Path.home() / '.ssh/kdbd_known_hosts'
if not known.is_file():
    raise SystemExit('缺少已验证的服务器身份记录，请先核对连接。')
remote = (root / 'deploy/pricing/update_remote.py').read_text()
print('请输入服务器密码。将保单分析和月度会员的新订单价格都调整为 9.90 元，并自动备份和验证。', flush=True)
result = subprocess.run([
    'ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
    '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
    '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
    'root@154.12.85.172', 'python3 -c ' + shlex.quote(remote),
])
if result.returncode:
    raise SystemExit('金额更新未完成，请发送上面的简短报错，不要发送密码。')
print('两项收款价格已验证为 9.90 元。已生成的订单仍保留原始金额；请重新打开收款页面。')
