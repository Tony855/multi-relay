#!/bin/bash
# v5 → v6 迁移的 Bash 包装。
# 用于老系统没有 Python 3.10+ 时，先调用系统 python3。
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"

# 检查 Python 版本
if ! "$PY" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"; then
    echo "错误：需要 Python 3.10+" >&2
    echo "当前版本：$("$PY" --version 2>&1)" >&2
    exit 1
fi

exec "$PY" "$SCRIPT_DIR/migrate-v5-to-v6.py" "$@"