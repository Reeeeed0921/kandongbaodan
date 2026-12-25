"""Sync vector sources, compile the production frontend and package it."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tarfile
import sys

folder = Path(__file__).resolve().parent
root = folder.parents[1]
shutil.copy2(folder / 'dock_symbols.dart', root / 'frontend/lib/widgets/dock_symbols.dart')
# Upload illustrations share this production frontend release with dock icons.
upload = root / 'icon/upload'
if upload.is_dir():
    subprocess.run([sys.executable, str(upload / 'prepare.py')], check=True)
    shutil.copy2(upload / 'upload_source_button.dart', root / 'frontend/lib/widgets/upload_source_button.dart')
    assets = root / 'frontend/assets/icons/upload'
    assets.mkdir(parents=True, exist_ok=True)
    for source in (upload / 'exports').glob('*.png'):
        shutil.copy2(source, assets / source.name)

web = root / '.local/navigation-web'
subprocess.run([
    str(Path.home() / 'flutter/bin/flutter'), 'build', 'web', '--release',
    '--no-web-resources-cdn', '--dart-define=KDBD_API_BASE_URL=https://kandong.quest',
    '--dart-define=AUTH_MOCK_ENABLED=false', '--output=' + str(web),
], cwd=root / 'frontend', check=True)
# Incremental Flutter builds may omit unchanged web files for a custom output
# directory. Always include the current brand icons and manifests explicitly.
for source in (root / 'frontend/web').rglob('*'):
    if not source.is_file() or source.name.startswith('.'):
        continue
    name = source.relative_to(root / 'frontend/web')
    if str(name) in {'index.html', 'flutter_bootstrap.js', 'flutter_service_worker.js'}:
        continue
    target = web / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
# Let browsers with an older Flutter worker migrate to this uncached release.
(web / 'flutter_service_worker.js').write_text('''self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil((async () => {
  await self.registration.unregister();
  const tabs = await self.clients.matchAll({type: 'window'});
  for (const tab of tabs) if ('navigate' in tab) await tab.navigate(tab.url);
})()));
''')
package = folder / 'package'
package.mkdir(exist_ok=True)
files = {str(p.relative_to(web)): hashlib.sha256(p.read_bytes()).hexdigest()
         for p in sorted(web.rglob('*')) if p.is_file() and not p.name.startswith('.')}
release = {'api_base': 'https://kandong.quest', 'auth_mock': False, 'files': files,
           'symbol_source_sha256': hashlib.sha256((folder / 'dock_symbols.dart').read_bytes()).hexdigest()}
managed = [root / 'icon/navigation/dock_symbols.dart',
           root / 'frontend/lib/config/navigation_items.dart',
           root / 'frontend/lib/widgets/glass_bottom_navigation.dart',
           root / 'frontend/lib/pages/home_page.dart', root / 'frontend/pubspec.yaml']
if upload.is_dir():
    managed += [upload / 'upload_source_button.dart'] + sorted((upload / 'exports').glob('*.png')) + sorted((upload / 'source').glob('*.png'))
release['managed_sources'] = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in managed}
(package / 'release.json').write_text(json.dumps(release, indent=2))
with tarfile.open(package / 'web.tar.gz', 'w:gz') as tar:
    for name in files:
        tar.add(web / name, arcname=name)
    tar.add(package / 'release.json', arcname='_release.json')
print('导航与上传图标的网页更新包已生成。')
