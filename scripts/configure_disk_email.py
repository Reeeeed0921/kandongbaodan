"""SMTP credentials stay in terminal memory and server /etc; never in project."""
import getpass
import json
from pathlib import Path
import shlex
import subprocess

root = Path(__file__).resolve().parents[1]
known = Path.home() / '.ssh/kdbd_known_hosts'
if not known.is_file():
    raise SystemExit('缺少已验证的服务器身份记录，请先核对连接。')
print('配置磁盘告警邮件。授权码只在本机终端输入，不会写入项目。')
recipient = input('收件邮箱 [hong040921@163.com]：').strip() or 'hong040921@163.com'
sender = input('发信邮箱：').strip()
domain = sender.rsplit('@', 1)[-1].lower()
host_default = {'163.com': 'smtp.163.com', '126.com': 'smtp.126.com',
                'qq.com': 'smtp.qq.com'}.get(domain, '')
host = input('SMTP 服务器' + (f' [{host_default}]' if host_default else '') + '：').strip() or host_default
security = input('加密方式 ssl / starttls [ssl]：').strip() or 'ssl'
port_default = '465' if security == 'ssl' else '587'
port = input(f'SMTP 端口 [{port_default}]：').strip() or port_default
username = input(f'登录账号 [{sender}]：').strip() or sender
password = getpass.getpass('邮箱 SMTP 授权码（输入不显示）：')
values = {'DISK_ALERT_EMAIL_TO': recipient, 'SMTP_HOST': host, 'SMTP_PORT': port,
          'SMTP_SECURITY': security, 'SMTP_USERNAME': username, 'SMTP_PASSWORD': password, 'SMTP_FROM': sender}
if (not sender or not host or not password or security not in ('ssl', 'starttls')
        or not port.isdigit() or not 1 <= int(port) <= 65535
        or any(any(ord(c) < 32 for c in v) for v in values.values())):
    raise SystemExit('邮件配置不完整或格式不正确。')
remote = (root / 'deploy/resource-guards/configure_email_remote.py').read_text()
print('接下来请输入服务器登录密码。会先发送测试邮件，通过后再启用告警。', flush=True)
result = subprocess.run([
    'ssh', '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
    '-o', 'UserKnownHostsFile=' + str(known), '-o', 'StrictHostKeyChecking=yes',
    '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
    'root@154.12.85.172', 'python3 -c ' + shlex.quote(remote),
], input=json.dumps(values).encode())
if result.returncode:
    raise SystemExit('邮件告警尚未启用，请检查上面的简短报错，不要发送授权码或密码。')
print('邮件告警已启用，请检查收件箱和垃圾邮件。')
