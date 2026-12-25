"""Read-only comparison; never overwrites local or server source files."""
from pathlib import Path
import difflib
import json
import shlex
import subprocess

root = Path(__file__).resolve().parents[2]
ssh_dir = root / '.local/deploy-staging/ssh'
ssh = ['ssh', '-i', str(ssh_dir / 'deploy_key'), '-o',
       'UserKnownHostsFile=' + str(ssh_dir / 'known_hosts'),
       '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes',
       '-o', 'ConnectTimeout=12', 'root@154.12.85.172']
review = root / '.local/rate-limit-server-review'
review.mkdir(parents=True, exist_ok=True)
manifest = json.loads((Path(__file__).parent / 'manifest.json').read_text())
diffs = []
for entry in manifest['files']:
    name = entry['path']
    remote = '/opt/kandongbaodan/backend/' + name
    result = subprocess.run(ssh + ['if test -f ' + shlex.quote(remote) + '; then cat ' + shlex.quote(remote) + '; fi'],
                            capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise SystemExit(result.stderr)
    output = review / name
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.stdout)
    local = (root / 'backend' / name).read_text()
    diffs.extend(difflib.unified_diff(result.stdout.splitlines(True), local.splitlines(True),
                                    fromfile='server/' + name, tofile='local/' + name))
(review / 'server-to-local.diff').write_text(''.join(diffs))
print('Read-only server comparison saved to', review / 'server-to-local.diff')
