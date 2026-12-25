"""Compatibility entry point: icon updates are managed in the root icon folder."""
from pathlib import Path
import runpy
runpy.run_path(str(Path(__file__).resolve().parents[2] / 'icon' / 'deploy.py'), run_name='__main__')
