#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

echo "==> ruff check simulator/"
ruff check simulator/

echo "==> mypy simulator/app.py"
mypy simulator/app.py

echo "==> pytest simulator/tests/"
"$PYTHON_BIN" -m pytest simulator/tests/ -v
