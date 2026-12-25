"""Delegate to the Mac architecture-aware environment checker."""
from pathlib import Path
import subprocess
root = Path(__file__).resolve().parents[2]
raise SystemExit(subprocess.call(['/bin/bash', str(root / 'scripts/mac/bootstrap_mac.sh'), 'check'], cwd=root))
