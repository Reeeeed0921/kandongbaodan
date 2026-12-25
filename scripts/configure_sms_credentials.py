"""Interactively save the RAM user's SMS credentials without terminal echo."""
from getpass import getpass
from pathlib import Path
import os
import sys

from dotenv import set_key

env_path = Path(__file__).resolve().parents[1] / 'backend' / '.env'
if not env_path.is_file():
    sys.exit('找不到 backend/.env，请勿继续。')

print('请从阿里云创建用户时保存的密钥文件中复制两项内容。')
print('粘贴时屏幕不会显示字符，粘贴后按回车。请不要把密钥发送到聊天中。')
key_id = getpass('AccessKey ID：').strip()
key_secret = getpass('AccessKey Secret：').strip()
if not key_id or not key_secret or any(c in key_id + key_secret for c in '\r\n'):
    sys.exit('没有保存：密钥不能为空或包含换行。')

set_key(str(env_path), 'ALIYUN_SMS_ACCESS_KEY_ID', key_id, quote_mode='always')
set_key(str(env_path), 'ALIYUN_SMS_ACCESS_KEY_SECRET', key_secret, quote_mode='always')
os.chmod(env_path, 0o600)
print('已保存。请回到聊天告诉我“填好了”，我会继续检查并重启本地服务。')
