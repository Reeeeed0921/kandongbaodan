"""Build a narrow, contextual backend update; excludes secrets and user data."""
import difflib
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / '.local/resource-guards-backup-20261125'
MODIFIED = ['app/config.py', 'app/main.py', 'app/api/policies.py', 'app/api/payments.py',
            'app/parsers/pdf_parser.py', 'app/services/document_parser.py',
            'app/services/policy_storage.py']
ADDED = ['app/services/processing_slots.py', 'app/services/pdf_limits.py',
         'app/services/disk_monitor.py', 'app/services/disk_email.py']


def prepare():
    files = {}
    for name in MODIFIED:
        old = (BASELINE / name).read_text().splitlines(keepends=True)
        new = (ROOT / 'backend' / name).read_text().splitlines(keepends=True)
        hunks = []
        for group in difflib.SequenceMatcher(None, old, new, autojunk=False).get_grouped_opcodes(3):
            hunks.append({'old': ''.join(old[group[0][1]:group[-1][2]]),
                          'new': ''.join(new[group[0][3]:group[-1][4]])})
        # Also allow upgrading the previously prepared/deployed 200-page version.
        for hunk in hunks:
            if name == 'app/config.py' and 'pdf_max_pages: int = Field(default=80,' in hunk['new']:
                hunk['previous'] = hunk['new'].replace(
                    'pdf_max_pages: int = Field(default=80,', 'pdf_max_pages: int = Field(default=200,')
        files[name] = {'hunks': hunks, 'local_sha256': hashlib.sha256(''.join(new).encode()).hexdigest()}
    for name in ADDED:
        content = (ROOT / 'backend' / name).read_text()
        files[name] = {'content': content, 'local_sha256': hashlib.sha256(content.encode()).hexdigest()}
    package = {'version': 1, 'files': files}
    encoded = json.dumps(package, ensure_ascii=False).encode()
    target = Path(__file__).with_name('package.json')
    target.write_bytes(encoded)
    return target, hashlib.sha256(encoded).hexdigest()


if __name__ == '__main__':
    target, digest = prepare()
    print(json.dumps({'package': str(target), 'sha256': digest, 'bytes': target.stat().st_size}))
