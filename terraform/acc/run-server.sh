#!/bin/sh
# Starts a throwaway NetLoom on http://127.0.0.1:${PORT:-7799} for the acceptance tests and
# writes its API token to $TOKEN_FILE. Run from the repository root.
set -eu
DATA=$(mktemp -d)
export NETLOOM_DB_PATH="$DATA/netloom.db" NETLOOM_SECRET_KEY=acceptance-tests-only-0123456789abcdef \
  NETLOOM_ADMIN_PASSWORD=acceptance-Tests-1 NETLOOM_TLS_ENABLED=false NETLOOM_STUN_ENABLED=false \
  NETLOOM_RELAY_ENABLED=false NETLOOM_WG_CONFIG_PATH=/etc/wireguard NETLOOM_WG_INTERFACE=nltf0
mkdir -p /etc/wireguard  # wg-quick reads <iface>.conf from here: needs root (CI runs it with sudo)
cd backend
python -m alembic upgrade head >/dev/null
PYTHONPATH=. python ../terraform/acc/bootstrap.py > "${TOKEN_FILE:?}"
exec python -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-7799}"
