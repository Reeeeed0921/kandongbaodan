"""Update only brand icons and their HTML/manifest references; retain app code."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile


def install(root: Path, archive: bytes, backup: Path):
    assert root.is_dir() and (root / 'index.html').is_file()
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
        members = tar.getmembers()
        assert all(m.isfile() for m in members)
        hashes = json.load(tar.extractfile('assets.json'))
        version = hashes.pop('_version', '20261124')
        assert re.fullmatch(r'[a-z0-9-]{1,40}', version), 'Invalid icon version'
        allowed = {
            'favicon.png', f'favicon-kdbd-v{version}.png',
            'icons/Icon-192.png', 'icons/Icon-512.png',
            'icons/Icon-maskable-192.png', 'icons/Icon-maskable-512.png',
            f'icons/kdbd-180-v{version}.png', f'icons/kdbd-192-v{version}.png',
            f'icons/kdbd-512-v{version}.png',
        }
        assert len(members) == len(allowed) + 1
        assert {m.name for m in members} == allowed | {'assets.json'}
        assert set(hashes) == allowed
        files = {name: tar.extractfile(name).read() for name in allowed}
    for name, data in files.items():
        assert data.startswith(b'\x89PNG\r\n\x1a\n')
        assert hashlib.sha256(data).hexdigest() == hashes[name]
    html = (root / 'index.html').read_text()
    references = {
        'icon': f'favicon-kdbd-v{version}.png',
        'apple-touch-icon': f'icons/kdbd-180-v{version}.png',
        'manifest': f'manifest-kdbd-v{version}.json',
    }
    seen = set()

    def update_link(match):
        tag = match.group(0)
        rel = re.search(r'\brel\s*=\s*[\"\']([^\"\']+)[\"\']', tag, re.I)
        if not rel or rel.group(1) not in references:
            return tag
        name = rel.group(1)
        seen.add(name)
        return re.sub(r'\bhref\s*=\s*[\"\'][^\"\']*[\"\']',
                      'href="' + references[name] + '"', tag, count=1, flags=re.I)

    updated = re.sub(r'<link\b[^>]*>', update_link, html, flags=re.I)
    assert seen == set(references), 'Expected favicon, Apple icon and manifest links'
    manifest = json.loads((root / 'manifest.json').read_text())
    manifest['icons'] = [{'src': f'icons/kdbd-{size}-v{version}.png',
                          'sizes': f'{size}x{size}', 'type': 'image/png', 'purpose': 'any'}
                         for size in (192, 512)]
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    files.update({'manifest.json': manifest_bytes,
                  f'manifest-kdbd-v{version}.json': manifest_bytes,
                  'index.html': updated.encode()})
    backup.mkdir(mode=0o700, parents=True, exist_ok=False)
    originals = {}
    for name in files:
        target = root / name
        assert not target.is_symlink(), 'Review symlink before replacing: ' + name
        originals[name] = target.exists()
        if target.exists():
            saved = backup / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
    (backup / 'originals.json').write_text(json.dumps(originals))

    def atomic_write(target, data):
        target.parent.mkdir(parents=True, exist_ok=True)
        pending = target.with_name(target.name + '.icon-pending')
        pending.write_bytes(data)
        pending.chmod(0o644)
        os.replace(pending, target)

    try:
        # index.html is last, after every newly referenced asset is available.
        for name, data in files.items():
            atomic_write(root / name, data)
        for name, data in files.items():
            assert (root / name).read_bytes() == data
    except BaseException:
        for name, existed in originals.items():
            if existed:
                shutil.copy2(backup / name, root / name)
            else:
                (root / name).unlink(missing_ok=True)
        raise
    return {'status': 'icons updated', 'backup': str(backup), 'files': list(files)}


if __name__ == '__main__':
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    print(json.dumps(install(Path('/opt/kandongbaodan/web'), sys.stdin.buffer.read(),
                             Path('/opt/kandongbaodan/backups') / ('icons-' + stamp))))
