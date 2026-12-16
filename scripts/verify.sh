#!/usr/bin/env bash
set -euo pipefail

RUFF_BIN="${RUFF_BIN:-$(command -v ruff || echo /Users/nitrousoxide/.local/bin/ruff)}"
MYPY_BIN="${MYPY_BIN:-$(command -v mypy || echo /Users/nitrousoxide/.local/bin/mypy)}"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3)}"
if [ -x ".venv/bin/python3" ]; then
  PYTHON_BIN=".venv/bin/python3"
elif [ -x "/Users/nitrousoxide/code/huvo.ai/.venv/bin/python3" ]; then
  PYTHON_BIN="/Users/nitrousoxide/code/huvo.ai/.venv/bin/python3"
fi

echo "=== 1. Ruff Lint (ALL Repository Files) ==="
"$RUFF_BIN" check .

echo "=== 2. Mypy Typecheck (All 15 Source Files) ==="
"$MYPY_BIN" --ignore-missing-imports --follow-imports=silent \
  app.py backend/ scripts/monitor.py

echo "=== 3. Dead-Code Scan (Vulture) ==="
"$PYTHON_BIN" -m vulture app.py backend/ scripts/monitor.py --min-confidence 80

echo "=== 4. Full Pytest Suite ==="
"$PYTHON_BIN" -m pytest -q --ignore=tests/test_browser_simulator_e2e.py

echo "=== 5. Branch Coverage Floor (80%) ==="
"$PYTHON_BIN" -m pytest -q \
  --cov=app --cov=backend --cov-branch --cov-fail-under=80 \
  --ignore=tests/test_browser_simulator_e2e.py \
  -k "not test_run_audit_endpoint"

echo "=== 6. Playwright Browser, Viewport Matrix & axe-core Suite ==="
"$PYTHON_BIN" -m pytest -q tests/test_browser_simulator_e2e.py

echo "=== 7. Frontend Secret Leak Check ==="
if rg -n "HUVO_WEBHOOK_SECRETS|HUVO_META_ACCESS_TOKEN|ADMIN_TOKEN|GROQ_API_KEY" frontend/; then
  echo "ERROR: Server secret name referenced in frontend/"
  exit 1
fi

echo "ALL CHECKS PASSED"
