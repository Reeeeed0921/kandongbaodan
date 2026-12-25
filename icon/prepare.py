"""Export the current master and prepare an icon-only password SSH update."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import sys
import tarfile

try:
    from PIL import Image
except ImportError:
    raise SystemExit('当前 Python 缺少 Pillow。可使用项目环境：/opt/anaconda3/envs/kandongbaodan/bin/python icon/prepare.py')

folder = Path(__file__).resolve().parent
root = folder.parent
master = folder / 'source/master.png'
digest = hashlib.sha256(master.read_bytes()).hexdigest()
version = digest[:12]
exports = folder / 'exports' / version
exports.mkdir(parents=True, exist_ok=True)
package = folder / 'package'
package.mkdir(exist_ok=True)
image = Image.open(master)
if image.width != image.height or image.width < 512:
    raise SystemExit('母版需要是至少 512 × 512 的正方形图片。')
sizes = {
    'favicon.png': 64, f'favicon-kdbd-v{version}.png': 64,
    'icons/Icon-192.png': 192, 'icons/Icon-512.png': 512,
    'icons/Icon-maskable-192.png': 192, 'icons/Icon-maskable-512.png': 512,
    f'icons/kdbd-180-v{version}.png': 180,
    f'icons/kdbd-192-v{version}.png': 192,
    f'icons/kdbd-512-v{version}.png': 512,
}
for name, size in sizes.items():
    output = exports / name
    output.parent.mkdir(parents=True, exist_ok=True)
    image.resize((size, size), Image.Resampling.LANCZOS).save(output, optimize=True)
hashes = {name: hashlib.sha256((exports / name).read_bytes()).hexdigest() for name in sizes}
(package / 'assets.json').write_text(json.dumps({'_version': version, **hashes}, indent=2))
with tarfile.open(package / 'icons.tar.gz', 'w:gz') as tar:
    for name in sizes:
        tar.add(exports / name, arcname=name)
    tar.add(package / 'assets.json', arcname='assets.json')

references = {
    'icon': f'favicon-kdbd-v{version}.png',
    'apple-touch-icon': f'icons/kdbd-180-v{version}.png',
    'manifest': f'manifest-kdbd-v{version}.json',
}

def update_link(match):
    tag = match.group(0)
    rel = re.search(r'\brel\s*=\s*[\"\']([^\"\']+)[\"\']', tag, re.I)
    if not rel or rel.group(1) not in references:
        return tag
    return re.sub(r'\bhref\s*=\s*[\"\'][^\"\']*[\"\']',
                  'href="' + references[rel.group(1)] + '"', tag, count=1, flags=re.I)

for web in (root / 'frontend/web', root / 'frontend/build/web'):
    if not web.is_dir():
        continue
    for name in sizes:
        target = web / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exports / name, target)
    index = web / 'index.html'
    index.write_text(re.sub(r'<link\b[^>]*>', update_link, index.read_text(), flags=re.I))
    manifest_file = web / 'manifest.json'
    manifest = json.loads(manifest_file.read_text())
    manifest['icons'] = [{'src': f'icons/kdbd-{size}-v{version}.png', 'sizes': f'{size}x{size}',
                          'type': 'image/png', 'purpose': 'any'} for size in (192, 512)]
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    manifest_file.write_text(text)
    (web / f'manifest-kdbd-v{version}.json').write_text(text)

(folder / 'current.json').write_text(json.dumps({
    'version': version, 'master_sha256': digest, 'master': 'source/master.png',
    'exports': f'exports/{version}', 'archive': 'package/icons.tar.gz',
    'sizes': [64, 180, 192, 512],
}, indent=2))
print('本地图标和更新包已准备好，版本：' + version)
print('图标文件夹：' + str(folder))
