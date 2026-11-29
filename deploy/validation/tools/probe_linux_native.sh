#!/bin/sh
# 只读探测 wrapper/linux 下的 shipped .so（实现在 probe_linux_native.py）。
# 用法: sh probe_linux_native.sh <wtpy>/wtpy/wrapper/linux [python 解释器]
set -u
DIR="${1:?usage: probe_linux_native.sh <wrapper/linux dir> [python]}"
shift || true
PY="${1:-python3}"
export LD_LIBRARY_PATH="$DIR:${LD_LIBRARY_PATH:-}"
exec "$PY" "$(dirname "$0")/probe_linux_native.py" "$DIR"
