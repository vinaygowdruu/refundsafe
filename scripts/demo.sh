#!/usr/bin/env bash
# Shows what a milestone can do. By default a lost reply and a crash;
# ./scripts/demo.sh 1 shows M1.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
MILESTONE="${1:-3}"
if [ "$MILESTONE" = 5 ]; then
  echo "A small \"break it\" run: 200 payments while processes are killed. About 30 seconds."
  exec ./scripts/break_it.sh 1 --count 200
fi
PYTHONPATH="src:." PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" "scripts/demo_m$MILESTONE.py"
