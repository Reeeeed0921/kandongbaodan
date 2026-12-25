"""Delegate to the Mac architecture-aware bootstrap."""
from pathlib import Path
import subprocess
import sys
root = Path(__file__).resolve().parents[2]
raise SystemExit(subprocess.call(['/bin/bash', str(root / 'scripts/mac/bootstrap_mac.sh'), 'start'], cwd=root))
