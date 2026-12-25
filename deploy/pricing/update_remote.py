"""Update the two production product prices without altering existing orders."""
from pathlib import Path
from datetime import datetime, timezone
import json
import os
import re
import shutil
import subprocess
import time

TARGET = '9.90'


def runtime_env():
    pid = subprocess.check_output(['systemctl', 'show', 'kandongbaodan', '-p', 'MainPID', '--value'], text=True).strip()
    assert pid.isdigit() and pid != '0', '后端未运行，请先检查服务'
    result = {}
    for item in Path('/proc/' + pid + '/environ').read_bytes().split(b'\0'):
        if b'=' in item:
            key, value = item.split(b'=', 1)
            result[key.decode()] = value.decode()
    return result


def wait_healthy():
    for _ in range(30):
        result = subprocess.run(['curl', '-fsS', '--max-time', '2',
                                 'http://127.0.0.1:8001/health'], capture_output=True, text=True)
        if result.returncode == 0 and json.loads(result.stdout).get('status') == 'ok':
            return
        time.sleep(1)
    raise RuntimeError('后端未恢复健康状态')


def update():
    env = runtime_env()
    assert env.get('ALIPAY_ENV') == 'production', '当前并非生产收款环境，停止修改'
    skus = [env.get('ALIPAY_ANALYSIS_SKU', 'policy_analysis'),
            env.get('ALIPAY_MEMBERSHIP_SKU', 'membership_month')]
    assert len(set(skus)) == 2
    assert all(re.fullmatch(r'[A-Za-z0-9_-]{1,64}', s) for s in skus)
    catalog = json.loads(env.get('ALIPAY_PRODUCTS_JSON', '{}'))
    assert all(isinstance(catalog.get(s), dict) and catalog[s].get('subject') for s in skus), '现行商品配置不完整'
    before = {s: catalog[s]['amount'] for s in skus}
    for sku in skus:
        catalog[sku]['amount'] = TARGET
    config = Path('/etc/kandongbaodan/alipay_production.env')
    assert config.is_file() and not config.is_symlink()
    sources = subprocess.check_output(['systemctl', 'show', 'kandongbaodan', '-p', 'EnvironmentFiles'], text=True)
    assert str(config) in sources, '生产收款配置未被服务加载'
    original = config.read_text()
    # Single-quoted systemd values keep JSON escapes literal. Escape apostrophes
    # as JSON unicode sequences so subjects cannot terminate the outer quotes.
    value = json.dumps(catalog, ensure_ascii=True, separators=(',', ':')).replace("'", '\\u0027')
    assignment = "ALIPAY_PRODUCTS_JSON='" + value + "'"
    lines = [line for line in original.splitlines() if not re.match(r'^\s*ALIPAY_PRODUCTS_JSON\s*=', line)]
    updated = '\n'.join(lines).rstrip() + '\n' + assignment + '\n'
    backup = Path('/opt/kandongbaodan/backups') / ('pricing-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(mode=0o700)
    saved = backup / 'alipay_production.env'
    shutil.copy2(config, saved)
    saved.chmod(0o600)
    print('已备份收款配置，正在更新两项价格为 9.90 元……', flush=True)
    try:
        pending = config.with_name(config.name + '.price-pending')
        pending.write_text(updated)
        pending.chmod(0o600)
        os.replace(pending, config)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        wait_healthy()
        effective = json.loads(runtime_env()['ALIPAY_PRODUCTS_JSON'])
        assert all(effective[s]['amount'] == TARGET for s in skus), '新进程未读取到正确金额'
        # Both UI prices and server order creation consume this same catalog.
        response = subprocess.check_output(['curl', '-fsS', '--max-time', '10',
            'http://127.0.0.1:8001/api/v1/payments/catalog'], text=True)
        public = json.loads(response)
        assert all(public[s]['amount'] == TARGET for s in skus), '收款接口金额核验失败'
    except BaseException:
        shutil.copy2(saved, config)
        subprocess.run(['systemctl', 'restart', 'kandongbaodan'], check=True)
        wait_healthy()
        raise
    result = {'status': 'prices updated', 'before': before,
              'after': {s: TARGET for s in skus}, 'backup': str(backup),
              'existing_orders': 'unchanged'}
    (backup / 'result.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    print(json.dumps(update(), ensure_ascii=False), flush=True)
