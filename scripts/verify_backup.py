#!/usr/bin/env python3
"""Prove that a NetLoom SQLite backup can be restored, without touching it.

Usage (inside the NetLoom container, or from a checkout with the backend requirements):

    python scripts/verify_backup.py data/backups/auto-20261213-030000.db
    docker exec netloom python /scripts/verify_backup.py /app/data/backups/auto-20261213-030000.db

Copies the file into a temporary directory, runs PRAGMA integrity_check, migrates the
copy with `alembic upgrade head` (the same thing a restore does) and prints the row count
of every table. Exit code 0: restorable; 1: missing file; 2: not restorable.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_backend = Path(__file__).resolve().parents[1] / "backend"
# From a checkout the backend is ../backend; inside the container it is /app.
sys.path.insert(0, str(_backend if _backend.is_dir() else Path("/app")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("backup", help="a .db backup file (netloom.db snapshot)")
    args = parser.parse_args(argv)
    path = Path(args.backup)
    if not path.is_file():
        print(f"ERROR: {path} does not exist", file=sys.stderr)
        return 1

    from app.services.backup_service import BackupError, verify_backup

    try:
        report = verify_backup(path)
    except BackupError as e:
        print(f"NOT RESTORABLE: {path}: {e}", file=sys.stderr)
        return 2
    print(f"Backup:     {report['file']} ({report['size']} bytes)")
    print(f"Integrity:  {report['integrity']}")
    print(f"Schema:     {report['revision_before']} -> {report['revision_after']} (alembic upgrade head on a copy)")
    print("Rows per table:")
    width = max((len(t) for t in report["tables"]), default=0)
    for table, count in report["tables"].items():
        print(f"  {table:<{width}}  {count}")
    print(f"RESTORABLE: {sum(report['tables'].values())} rows in {len(report['tables'])} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
