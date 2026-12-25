"""Export the three transparent upload illustrations and sync runtime copies."""
from pathlib import Path
import shutil
import subprocess
import sys
try:
    from PIL import Image
except ImportError:
    runtime = Path('/opt/anaconda3/envs/kandongbaodan/bin/python')
    if runtime.is_file() and Path(sys.executable) != runtime:
        raise SystemExit(subprocess.run([str(runtime), __file__]).returncode)
    raise SystemExit('当前 Python 缺少 Pillow，请使用项目 Python 环境重新生成。')
folder = Path(__file__).resolve().parent
root = folder.parents[1]
(folder / 'exports').mkdir(exist_ok=True)
assets = root / 'frontend/assets/icons/upload'
assets.mkdir(parents=True, exist_ok=True)
for name in ['file', 'album', 'camera']:
    with Image.open(folder / 'source' / (name + '.png')) as image:
        assert image.mode == 'RGBA', '请保留透明 PNG 母版'
        target = folder / 'exports' / (name + '.png')
        image.resize((256, 256), Image.Resampling.LANCZOS).save(target, optimize=True)
    shutil.copy2(target, assets / target.name)
shutil.copy2(folder / 'upload_source_button.dart', root / 'frontend/lib/widgets/upload_source_button.dart')
print('上传入口图标已导出并同步。')
