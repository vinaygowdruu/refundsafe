#!/usr/bin/env bash
# Sets up RefundSafe on Ubuntu (WSL or a server), without Docker.
# Safe to run again: it keeps existing databases and an existing .env.
set -euo pipefail
cd "$(dirname "$0")/.."

VENV="${REFUNDSAFE_VENV:-$HOME/.venvs/refundsafe}"   # outside /mnt, which is slow
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }
as_postgres() {
  if [ "$(id -u)" = 0 ]; then (cd / && runuser -u postgres -- "$@")
  else (cd / && sudo -u postgres "$@"); fi
}

echo "1/4 Checking Python and PostgreSQL"
PYTHON=""
for p in python3.13 python3.12 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys, ensurepip; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
    PYTHON="$p"; break
  fi
done
if [ -z "$PYTHON" ] || ! command -v pg_ctlcluster >/dev/null; then
  as_root apt-get update -q
  as_root apt-get install -y -q python3 python3-venv postgresql
  PYTHON="${PYTHON:-python3}"
fi
"$PYTHON" -c 'import sys; sys.exit("Python 3.12 or newer is needed. Ubuntu 24.04 has it." if sys.version_info < (3, 12) else 0)'

echo "2/4 Starting PostgreSQL"
as_postgres psql -qAtc 'SELECT 1' >/dev/null 2>&1 || as_root service postgresql start
for _ in $(seq 20); do as_postgres psql -qAtc 'SELECT 1' >/dev/null 2>&1 && break; sleep 0.5; done
VERSION=$(as_postgres psql -qAtc 'SHOW server_version_num')
PORT=$(as_postgres psql -qAtc 'SHOW port')
[ "$VERSION" -ge 160000 ] || { echo "PostgreSQL 16 or newer is needed. Ubuntu 24.04 has it."; exit 1; }

echo "3/4 Preparing databases"
make_role() {   # role, password
  printf '%s\n' \
    "SELECT format('CREATE ROLE %I LOGIN', :'r') WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'r') \\gexec" \
    "ALTER ROLE :\"r\" PASSWORD :'p';" | as_postgres psql -q -v ON_ERROR_STOP=1 -v r="$1" -v p="$2"
}
make_db() {     # database, owner
  printf '%s\n' \
    "SELECT format('CREATE DATABASE %I OWNER %I ENCODING ''UTF8'' TEMPLATE template0', :'d', :'o') WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = :'d') \\gexec" \
    "REVOKE ALL ON DATABASE :\"d\" FROM PUBLIC;" | as_postgres psql -q -v ON_ERROR_STOP=1 -v d="$1" -v o="$2"
}
secret() { "$PYTHON" -c 'import secrets; print(secrets.token_hex(16))'; }
if [ ! -f .env ]; then
  OURS=$(secret); BANK=$(secret)
  make_role refundsafe "$OURS"
  make_role bank_sim "$BANK"
  umask 077
  cat > .env.new <<END
DATABASE_URL=postgresql://refundsafe:$OURS@127.0.0.1:$PORT/refundsafe
TEST_DATABASE_URL=postgresql://refundsafe:$OURS@127.0.0.1:$PORT/refundsafe_test
BANK_DATABASE_URL=postgresql://bank_sim:$BANK@127.0.0.1:$PORT/bank_sim
BANK_TEST_DATABASE_URL=postgresql://bank_sim:$BANK@127.0.0.1:$PORT/bank_sim_test
END
  mv .env.new .env
  umask 022
fi
if ! grep -q '^APP_DATABASE_URL=' .env; then   # added in M1
  APP=$(secret)
  make_role refundsafe_app "$APP"
  printf 'APP_DATABASE_URL=postgresql://refundsafe_app:%s@127.0.0.1:%s/refundsafe\nTEST_APP_DATABASE_URL=postgresql://refundsafe_app:%s@127.0.0.1:%s/refundsafe_test\n' \
    "$APP" "$PORT" "$APP" "$PORT" >> .env
fi
make_db refundsafe refundsafe
make_db refundsafe_test refundsafe
as_postgres psql -q -c 'SET client_min_messages = warning' \
  -c 'GRANT CONNECT ON DATABASE refundsafe, refundsafe_test TO refundsafe_app' \
  -c 'GRANT refundsafe_app TO refundsafe'   # lets tests act as the application
make_db bank_sim bank_sim
make_db bank_sim_test bank_sim

echo "4/4 Installing Python packages and creating tables"
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
FROM=()   # offline/ is made by scripts/offline_bundle.sh
[ ! -d offline/wheels ] || FROM=(--no-index --find-links offline/wheels)
"$VENV/bin/pip" install -q --disable-pip-version-check "${FROM[@]}" -r requirements.lock
PYTHONPATH=src "$VENV/bin/python" -m refundsafe.db

echo
echo "Ready: $("$VENV/bin/python" --version), PostgreSQL $(as_postgres psql -qAtc 'SHOW server_version')"
