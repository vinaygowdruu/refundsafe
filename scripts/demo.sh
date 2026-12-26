#!/usr/bin/env bash
# Shows what the latest milestone can do.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" scripts/demo.py
