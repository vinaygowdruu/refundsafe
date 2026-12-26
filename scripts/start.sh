#!/usr/bin/env bash
# Starts everything, with sample payments. Then open http://localhost:8160
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"
[ -x "$VENV/bin/python" ] || { echo "Run scripts/setup.sh first."; exit 1; }
if ! command -v pg_isready >/dev/null || ! pg_isready -q; then
  echo "PostgreSQL is not running. Starting it."
  if [ "$(id -u)" = 0 ]; then service postgresql start; else sudo service postgresql start; fi
  for _ in $(seq 20); do pg_isready -q && break; sleep 0.5; done
fi
export PYTHONPATH="src:." PYTHONDONTWRITEBYTECODE=1
exec "$VENV/bin/python" scripts/start.py
