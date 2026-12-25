"""Portable local entry point; credentials come from .env or the environment."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

def main():
    root = Path(__file__).resolve().parent
    selected = root.parent / '.local/current'
    if sys.platform == 'darwin':
        interpreter = selected / 'bin/python3'
        if not interpreter.is_file():
            raise SystemExit('请先双击根目录的“首次安装.command”准备 Mac 环境。')
        if Path(sys.prefix).resolve() != selected.resolve() or os.environ.get('KDBD_BUNDLED_DYLD') != '1':
            environment = os.environ.copy()
            native = str(root.parent / 'runtime/native/current')
            environment['DYLD_LIBRARY_PATH'] = native + (':' + environment['DYLD_LIBRARY_PATH'] if environment.get('DYLD_LIBRARY_PATH') else '')
            environment['KDBD_BUNDLED_DYLD'] = '1'
            raise SystemExit(subprocess.call([str(interpreter), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=root, env=environment))
    os.chdir(root)
    from dotenv import load_dotenv
    load_dotenv(root / '.env', override=False)
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=int(os.getenv('API_PORT', '8001')))
    args = parser.parse_args()
    os.environ.setdefault('APP_ENV', 'development')
    os.environ.setdefault('DATA_DIR', str(root / 'data'))
    os.environ.setdefault('HF_HOME', str(root / 'model_cache'))
    os.environ.setdefault('PADDLE_PDX_CACHE_HOME', str(root / 'paddle_cache'))
    os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
    os.environ.setdefault('OMP_NUM_THREADS', '4')
    os.environ.setdefault('MKL_NUM_THREADS', '4')
    import uvicorn
    uvicorn.run('app.main:app', host='127.0.0.1', port=args.port, access_log=False)

if __name__ == '__main__':
    main()
