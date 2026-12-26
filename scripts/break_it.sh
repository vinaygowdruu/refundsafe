#!/usr/bin/env bash
# The "break it" run: 1,000 payments for each of 5 seeds, while processes are killed.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
PYTHONPATH="src:.:tests" PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" -m break_it.run "$@"
