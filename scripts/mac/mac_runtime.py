"""Local Mac launcher; never displays credentials or treats a health check as analysis readiness."""
from pathlib import Path
import argparse
import importlib
import json
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'


def configure():
    os.chdir(BACKEND)
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    defaults = {'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
        'PADDLE_PDX_CACHE_HOME': str(BACKEND / 'paddle_cache'),
        'PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK': 'True', 'HF_HUB_OFFLINE': '1',
        'TRANSFORMERS_OFFLINE': '1', 'EMBEDDING_MODEL_NAME': str(BACKEND / 'models/bge-m3'),
        'OMP_NUM_THREADS': '4', 'MKL_NUM_THREADS': '4'}
    for key, value in defaults.items():
        os.environ.setdefault(key, value)
    from dotenv import load_dotenv
    load_dotenv(BACKEND / '.env', override=False)


def check(deep=False, api=False):
    result = {'platform': platform.system(), 'architecture': platform.machine(),
              'python': platform.python_version(), 'checks': {}, 'issues': []}
    if platform.system() != 'Darwin' or platform.machine() not in ('arm64', 'x86_64'):
        result['issues'].append('请在 Apple 芯片或 Intel 的 Mac 上使用本运行包。')
    for name in ('numpy', 'torch', 'pymilvus', 'milvus_lite', 'pymilvus.model.hybrid',
                 'FlagEmbedding', 'paddle', 'paddleocr', 'pymupdf', 'openai', 'fastapi'):
        try:
            module = importlib.import_module(name)
            if not Path(module.__file__).resolve().is_relative_to(ROOT):
                raise RuntimeError('External Python environment')
            result['checks'][name] = 'ok'
        except Exception as exc:
            result['issues'].append(f'{name} 不可用（{type(exc).__name__}），请重新运行首次安装脚本并保留终端信息。')
    files = ['models/bge-m3/' + name for name in ('config.json', 'pytorch_model.bin', 'tokenizer.json',
              'tokenizer_config.json', 'colbert_linear.pt', 'sparse_linear.pt')]
    for model in ('PP-OCRv5_server_det', 'PP-OCRv5_server_rec'):
        files.extend(f'paddle_cache/official_models/{model}/{name}'
                     for name in ('inference.json', 'inference.pdiparams', 'inference.yml'))
    for name in files:
        path = BACKEND / name
        if not path.is_file() or path.stat().st_size == 0:
            result['issues'].append('模型文件缺失或为空：' + name)
    key = os.environ.get('DEEPSEEK_API_KEY')
    result['checks']['deepseek_key_present'] = bool(key)
    result['checks']['radar_search_key_present'] = bool(os.environ.get('DEEPSEEK_SEARCH_API_KEY'))
    result['checks']['radar_fetch_key_present'] = bool(os.environ.get('DEEPSEEK_FETCH_API_KEY'))
    if not key:
        result['issues'].append('缺少 DeepSeek 密钥，请检查后端 .env 配置。')
    if deep and not result['issues']:
        try:
            from app.embeddings.hybrid_embedding_engine import BgeM3HybridEmbeddingEngine
            from pymilvus import MilvusClient
            engine = BgeM3HybridEmbeddingEngine(model_name=str(BACKEND / 'models/bge-m3'))
            vector = engine.embed_query('虚构测试保单的等待期为九十日。')
            assert engine.check_vector(vector.dense) and engine.check_sparse(vector.sparse)
            with tempfile.TemporaryDirectory(prefix='kdbd-mac-check-') as directory:
                uri = str(Path(directory) / 'check.db')
                client = MilvusClient(uri=uri)
                try:
                    client.create_collection(collection_name='model_check', dimension=len(vector.dense))
                    client.insert('model_check', [{'id': 1, 'vector': vector.dense.tolist()}])
                    client.flush('model_check')
                    assert client.search('model_check', [vector.dense.tolist()], limit=1)[0][0]['id'] == 1
                finally:
                    client.close()
                    from milvus_lite.server_manager import server_manager_instance
                    server_manager_instance.release_server(uri)
            result['checks']['real_embedding_and_vector_search'] = True
            from app.ocr.ocr_engine import PaddleOcrEngine
            import pymupdf
            with pymupdf.open(BACKEND / 'test_data/radar/synthetic_critical_illness_policy.pdf') as document:
                png = document[0].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).tobytes('png')
            assert len(PaddleOcrEngine().recognize(png).strip()) > 20
            result['checks']['real_ocr'] = True
        except Exception as exc:
            result['issues'].append(f'真实模型检查失败（{type(exc).__name__}），请保留终端中的处理阶段。')
    if api and key:
        try:
            import httpx
            with httpx.Client(trust_env=False, timeout=20) as client:
                headers = {'Authorization': 'Bearer ' + key}
                base = os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com').rstrip('/')
                response = client.get(base + '/models', headers=headers)
                response.raise_for_status()
                assert os.environ.get('DEEPSEEK_MODEL', 'deepseek-flash') in [x['id'] for x in response.json()['data']]
                response = client.get(base + '/user/balance', headers=headers)
                response.raise_for_status()
                assert response.json().get('is_available')
            result['checks']['deepseek_model_and_balance'] = True
        except Exception as exc:
            result['issues'].append(f'DeepSeek 连接、模型或余额检查未通过（{type(exc).__name__}）。密钥未显示。')
    result['passed'] = not result['issues']
    return result


def start(no_browser=False):
    for port in (8001, 8080):
        with socket.socket() as connection:
            connection.settimeout(1)
            if connection.connect_ex(('127.0.0.1', port)) == 0:
                raise SystemExit(f'端口 {port} 已被占用，请关闭自己以前启动的开发服务。本程序不会结束已有服务。')
    result = check()
    if not result['passed']:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(1)
    children = []
    try:
        environment = os.environ.copy()
        children.append(subprocess.Popen([sys.executable, str(BACKEND / 'run_backend.py'), '--port', '8001'],
                                        cwd=BACKEND, env=environment))
        frontend = ROOT / 'frontend'
        children.append(subprocess.Popen([sys.executable, str(frontend / 'serve_web.py'), '--port', '8080'],
                                        cwd=frontend, env=environment))
        print('前端 http://127.0.0.1:8080/；后端 http://127.0.0.1:8001/docs。首次选择测试账号登录。', flush=True)
        print('请保持此终端运行，按 Ctrl+C 停止本启动器创建的服务。', flush=True)
        opened = no_browser
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while all(child.poll() is None for child in children):
            if not opened:
                try:
                    with opener.open('http://127.0.0.1:8001/health', timeout=1) as response:
                        if response.status == 200:
                            webbrowser.open('http://127.0.0.1:8080/')
                            opened = True
                except OSError:
                    pass
            time.sleep(.5)
        raise SystemExit('有服务提前退出，请查看终端中的报错。')
    except KeyboardInterrupt:
        print('\n正在停止本启动器创建的服务。', flush=True)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('start', 'check'))
    parser.add_argument('--deep', action='store_true')
    parser.add_argument('--api', action='store_true')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    configure()
    if args.action == 'start':
        start(args.no_browser)
    else:
        result = check(deep=args.deep, api=args.api)
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
