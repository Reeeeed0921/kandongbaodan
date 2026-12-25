"""Run on the Mac. Password-only SSH; no keys or credentials in the package."""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

root = Path(__file__).resolve().parents[1]
known = Path.home() / '.ssh/kdbd_known_hosts'
if not known.is_file():
    raise SystemExit('缺少已验证的服务器身份记录，请先核对连接。')
package = root / 'deploy/resource-guards/package.json'
manifest = json.loads(package.read_text())
for name, spec in manifest['files'].items():
    # Never deploy an old package after a local source change.
    current = (root / 'backend' / name).read_text()
    if hashlib.sha256(current.encode()).hexdigest() != spec['local_sha256']:
        raise SystemExit('本地代码已变化，请先重新生成更新包。')
remote = (root / 'deploy/resource-guards/update_remote.py').read_text()
print('请输入服务器密码。会备份并更新后端保护：全站同时4个、每账号1个、每份80页、磁盘告警。', flush=True)
print('收款金额和前端文件保持现有配置。', flush=True)
result = subprocess.run([
    'ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
    '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
    '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
    'root@154.12.85.172', 'python3 -c ' + shlex.quote(remote),
], input=package.read_bytes())
if result.returncode:
    raise SystemExit('保护更新未完成，请保留上面的简短报错；不要发送密码。')
print('服务器保护已更新并通过健康检查。邮件告警还需配置发信邮箱。')
