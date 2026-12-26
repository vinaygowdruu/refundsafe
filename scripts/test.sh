#!/usr/bin/env bash
# Checks the code style, then runs all tests.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
export PYTHONPATH="src:." PYTHONDONTWRITEBYTECODE=1
"$VENV/bin/ruff" check .
"$VENV/bin/ruff" format --check .
LIMIT=()
[ $# -gt 0 ] || LIMIT=(--cov-fail-under=90)   # only when all tests run
"$VENV/bin/python" -m pytest --cov=refundsafe --cov=bank_sim --cov-report=term "${LIMIT[@]}" "$@"
