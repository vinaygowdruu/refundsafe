#!/usr/bin/env bash
# Shows what a milestone can do. The newest one by default; ./scripts/demo.sh 1 shows M1.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
PYTHONPATH="src:." PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" "scripts/demo_m${1:-4}.py"
