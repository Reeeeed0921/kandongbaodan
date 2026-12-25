#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
ACTION="${1:-start}"
if [ "$(uname -s)" != "Darwin" ]; then
  echo "此运行包用于 macOS，请在苹果电脑上运行。"
  exit 1
fi
OS_MAJOR="$(SYSTEM_VERSION_COMPAT=0 /usr/bin/sw_vers -productVersion | /usr/bin/cut -d. -f1)"
if [ "$OS_MAJOR" -lt 12 ]; then
  echo "此包需要 macOS 12 或更新版本；检测到的系统版本较旧。"
  exit 1
fi
ARM_CAPABLE="$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null || true)"
TRANSLATED="$(/usr/sbin/sysctl -n sysctl.proc_translated 2>/dev/null || true)"
if [ "$ARM_CAPABLE" = "1" ] || [ "$TRANSLATED" = "1" ]; then
  CHIP="arm64"
else
  CHIP="$(uname -m)"
fi
case "$CHIP" in
  arm64|aarch64)
    CHIP="arm64"
    EXPECTED="f3e1cd83a7f1d70e58b0d69102c18bd6867d2f973068dc5cbfd5822e445c66df"
    ;;
  x86_64)
    EXPECTED="d38edc2df25e7e7f886c802bf2fa552422b097c509dbdcbae828827470356095"
    ;;
  *) echo "暂不支持此芯片：$CHIP"; exit 1 ;;
esac
echo "检测到 Mac 芯片：${CHIP}。使用包内 Python 和对应的离线安装文件。"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_CONFIG_FILE=/dev/null
unset PYTHONHOME PYTHONPATH || true
mkdir -p "$ROOT/.local" "$ROOT/.local/python/$CHIP"
if [ ! -f "$ROOT/runtime/native/$CHIP/libgomp.1.dylib" ]; then
  echo "缺少包内原生运行库，请完整解压压缩包。"
  exit 1
fi
if [ -e "$ROOT/runtime/native/current" ] && [ ! -L "$ROOT/runtime/native/current" ]; then
  echo "runtime/native/current 应为运行库链接，请保留并移走同名文件后重试。"
  exit 1
fi
ln -sfn "$CHIP" "$ROOT/runtime/native/current"
export DYLD_LIBRARY_PATH="$ROOT/runtime/native/current${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
export KDBD_BUNDLED_DYLD=1
LOCK="$ROOT/.local/install-$CHIP.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "另一个安装或启动窗口正在准备此环境，请等待它完成。"
  echo "若上次被强制终止，可移走 .local/install-$CHIP.lock 空文件夹后重试。"
  exit 1
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
ARCHIVE="$ROOT/runtime/archives/python-$CHIP.tar.gz"
if [ ! -f "$ARCHIVE" ]; then echo "缺少 Python 安装文件，请完整解压压缩包。"; exit 1; fi
BASE_PY="$ROOT/.local/python/$CHIP/python/bin/python3.11"
if [ ! -x "$BASE_PY" ]; then
  ACTUAL="$(/usr/bin/shasum -a 256 "$ARCHIVE" | /usr/bin/awk '{print $1}')"
  if [ "$ACTUAL" != "$EXPECTED" ]; then echo "Python 文件校验失败，请重新接收压缩包。"; exit 1; fi
  /usr/bin/tar -xzf "$ARCHIVE" -C "$ROOT/.local/python/$CHIP"
fi
ACTUAL_CHIP="$("$BASE_PY" -I -c 'import platform; print(platform.machine())')"
if [ "$ACTUAL_CHIP" != "$CHIP" ]; then echo "Python 与芯片不匹配，请保留终端信息供排查。"; exit 1; fi
LOCATION_ID="$(printf '%s' "$ROOT" | /usr/bin/shasum -a 256 | /usr/bin/cut -c1-12)"
ENV_DIR="$ROOT/.local/env-$CHIP-$LOCATION_ID"
ENV_PY="$ENV_DIR/bin/python3"
REQ="$ROOT/runtime/locks/requirements-$CHIP.lock"
REQ_HASH="$(/usr/bin/shasum -a 256 "$REQ" | /usr/bin/awk '{print $1}')"
if [ ! -x "$ENV_PY" ]; then
  "$BASE_PY" -I -m venv "$ENV_DIR"
fi
MARKER="$ENV_DIR/.kdbd-installed"
if [ ! -f "$MARKER" ] || [ "$(cat "$MARKER")" != "$REQ_HASH" ]; then
  echo "首次准备依赖，请保持此窗口开启。安装文件已包含在包内，无需 Homebrew 或管理员权限。"
  "$ENV_PY" -I -m pip install --no-index --only-binary=:all: --require-hashes \
    --find-links "$ROOT/runtime/wheels/common" --find-links "$ROOT/runtime/wheels/$CHIP" -r "$REQ"
  "$ENV_PY" -I -m pip check
  printf '%s' "$REQ_HASH" > "$MARKER"
fi
if [ -e "$ROOT/.local/current" ] && [ ! -L "$ROOT/.local/current" ]; then
  echo ".local/current 应为环境链接，当前同名文件需先保留并移走。"
  exit 1
fi
ln -sfn "$(basename "$ENV_DIR")" "$ROOT/.local/current"
rmdir "$LOCK"
trap - EXIT
case "$ACTION" in
  setup) echo "Mac 环境已准备完成。现在可以双击“启动看懂保单.command”。" ;;
  check) exec "$ENV_PY" -I "$ROOT/scripts/mac/mac_runtime.py" check --api ;;
  deep) exec "$ENV_PY" -I "$ROOT/scripts/mac/mac_runtime.py" check --deep --api ;;
  start) exec "$ENV_PY" -I "$ROOT/scripts/mac/mac_runtime.py" start ;;
  *) echo "未知操作：$ACTION"; exit 1 ;;
esac
