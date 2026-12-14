#!/bin/bash
# Manual backup of the SQLite DB and WireGuard configs (run from the install directory).
# The database is copied with SQLite's online backup API (consistent even in WAL mode while
# NetLoom runs) and checked with PRAGMA integrity_check. NetLoom also makes automatic daily
# backups by itself (data/backups/auto-*): see docs/BACKUPS.md.
set -euo pipefail
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="./data/backups"
mkdir -p "$BACKUP_DIR"

if [ -f "./data/netloom.db" ]; then
  DEST="$BACKUP_DIR/netloom_$TIMESTAMP.db"
  python3 - "./data/netloom.db" "$DEST" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=30)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
check = sqlite3.connect(sys.argv[2]).execute("PRAGMA integrity_check").fetchone()[0]
if check != "ok":
    sys.exit(f"integrity_check failed: {check}")
PY
  chmod 600 "$DEST"
  echo "DB backed up: $DEST"
fi

if [ -d "./config" ]; then
  tar -czf "$BACKUP_DIR/wg-config_$TIMESTAMP.tar.gz" ./config/
  chmod 600 "$BACKUP_DIR/wg-config_$TIMESTAMP.tar.gz"
  echo "WG configs backed up: $BACKUP_DIR/wg-config_$TIMESTAMP.tar.gz"
fi
