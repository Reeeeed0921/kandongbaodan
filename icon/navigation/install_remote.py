"""Install a verified Flutter web release while retaining a full rollback copy."""
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import uuid


def install(root: Path, data: bytes, backup: Path):
    assert root.is_dir() and not root.is_symlink()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        members = tar.getmembers()
        assert all(m.isfile() for m in members)
        assert sum(m.size for m in members) < 200 * 1024 * 1024
        release = json.load(tar.extractfile('_release.json'))
        assert release['api_base'] == 'https://kandong.quest'
        assert release['auth_mock'] is False
        hashes = release['files']
        transfer = set(release.get('transfer_files', hashes))
        assert transfer <= set(hashes)
        assert transfer | {'_release.json'} == {m.name for m in members}
        assert len(members) == len(transfer) + 1
        assert {'index.html', 'main.dart.js', 'flutter_bootstrap.js', 'manifest.json'} <= set(hashes)
        for name in hashes:
            path = PurePosixPath(name)
            assert not path.is_absolute() and '..' not in path.parts
        stage = root.with_name('.web-navigation-' + uuid.uuid4().hex)
        stage.mkdir(mode=0o755)
        try:
            for name, expected in hashes.items():
                if name in transfer:
                    content = tar.extractfile(name).read()
                else:
                    existing = root / name
                    assert existing.resolve().is_relative_to(root.resolve())
                    assert existing.is_file() and not existing.is_symlink(), name
                    content = existing.read_bytes()
                assert hashlib.sha256(content).hexdigest() == expected, name
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                target.chmod(0o644)
        except BaseException:
            shutil.rmtree(stage)
            raise
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    old = backup / 'web'
    os.rename(root, old)
    try:
        os.rename(stage, root)
        assert (root / 'main.dart.js').is_file()
    except BaseException:
        if root.exists():
            os.rename(root, backup / 'failed-web')
        os.rename(old, root)
        if stage.exists():
            shutil.rmtree(stage)
        raise
    (backup / 'release.json').write_text(json.dumps(release, indent=2))
    (backup / 'rollback.py').write_text(
        'from pathlib import Path\nimport os\n'
        'backup=Path(__file__).parent\n'
        'web=Path(' + repr(str(root)) + ')\n'
        "assert (backup/'web').is_dir()\n"
        "os.rename(web,backup/'replaced-web')\n"
        "os.rename(backup/'web',web)\n"
        "print('Previous website restored')\n"
    )
    return {'status': 'navigation updated', 'backup': str(backup), 'main_js_sha256': hashes['main.dart.js']}


if __name__ == '__main__':
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6]
    print('服务器已连接，正在接收网页更新包……', flush=True)
    archive = sys.stdin.buffer.read()
    print('文件接收完成，正在校验、备份和安装……', flush=True)
    result = install(Path('/opt/kandongbaodan/web'), archive,
                     Path('/opt/kandongbaodan/backups') / ('navigation-' + stamp))
    print(json.dumps(result))
