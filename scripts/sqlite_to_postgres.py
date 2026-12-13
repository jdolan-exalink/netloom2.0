#!/usr/bin/env python3
"""Copy a NetLoom SQLite database into an empty PostgreSQL database.

Usage (inside the NetLoom container or backend/ with the requirements installed):

    # 1. create the schema in PostgreSQL with the migrations
    NETLOOM_DATABASE_URL=postgresql+psycopg://netloom:pw@127.0.0.1:5432/netloom alembic upgrade head
    # 2. copy the data (NetLoom must be stopped so SQLite does not change meanwhile)
    python scripts/sqlite_to_postgres.py /app/data/netloom.db postgresql+psycopg://netloom:pw@127.0.0.1:5432/netloom

The tables come from the app models (Base.metadata), copied in foreign-key order inside
one transaction; then every id sequence is moved past the copied rows. It refuses to run
if the target already has data (other than the "All" group the migrations create), and
both databases must be at the same Alembic revision.
"""
from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

_backend = Path(__file__).resolve().parents[1] / "backend"
# From a checkout the backend is ../backend; inside the container it is /app.
sys.path.insert(0, str(_backend if _backend.is_dir() else Path("/app")))

from sqlalchemy import create_engine, inspect, select, text  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table on Base.metadata)
from app.database import Base  # noqa: E402

BATCH = 1000


class MigrationError(RuntimeError):
    pass


def _revision(conn) -> str | None:
    if "alembic_version" not in inspect(conn).get_table_names():
        return None
    return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _only_migration_seed(conn, table) -> bool:
    """`alembic upgrade head` itself creates the default "All" group (b1c2d3e4f5a7) and the
    Default organization (f14a0b1c2d3e): not user data."""
    if table.name == "organizations":
        rows = conn.execute(text("SELECT id, slug FROM organizations")).all()
        return [tuple(r) for r in rows] == [(1, "default")]
    if table.name != "peer_groups":
        return False
    names = conn.execute(text("SELECT name FROM peer_groups")).scalars().all()
    return names == ["All"]


def copy_database(sqlite_url: str, pg_url: str, out=print) -> dict[str, int]:
    """Copy every model table from `sqlite_url` into `pg_url`. Returns rows copied per table."""
    src_engine = create_engine(sqlite_url)
    dst_engine = create_engine(pg_url)
    if dst_engine.dialect.name != "postgresql":
        raise MigrationError("The target must be a PostgreSQL URL (postgresql+psycopg://...)")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the networks <-> peers cycle is expected (handled below)
        tables = Base.metadata.sorted_tables
    counts: dict[str, int] = {}
    try:
        with src_engine.connect() as src, dst_engine.begin() as dst:
            src_rev, dst_rev = _revision(src), _revision(dst)
            if dst_rev is None:
                raise MigrationError("PostgreSQL has no schema: run `alembic upgrade head` against it first")
            if src_rev != dst_rev:
                raise MigrationError(
                    f"Schema revisions differ (SQLite {src_rev}, PostgreSQL {dst_rev}): "
                    "upgrade both to the same version first"
                )
            for table in tables:
                if dst.execute(select(table).limit(1)).first() is not None and not _only_migration_seed(dst, table):
                    raise MigrationError(f"Target table {table.name} already has data: refusing to overwrite")

            # Cyclic foreign keys (networks <-> peers) cannot be satisfied in any table order and
            # NetLoom's FKs are not DEFERRABLE: skip FK triggers for this transaction only (the
            # rows come from a consistent database). Needs a superuser, like the official image's
            # POSTGRES_USER.
            try:
                dst.execute(text("SET LOCAL session_replication_role = replica"))
            except Exception as exc:
                raise MigrationError(
                    "The PostgreSQL user must be a superuser for the copy (session_replication_role)"
                ) from exc
            for table in reversed(tables):
                dst.execute(table.delete())  # only migration seed rows can be here (checked above)
            src_tables = set(inspect(src).get_table_names())
            for table in tables:
                if table.name not in src_tables:
                    counts[table.name] = 0
                    continue
                src_cols = {c["name"] for c in inspect(src).get_columns(table.name)}
                cols = [c for c in table.columns if c.name in src_cols]
                result = src.execute(select(*cols))
                n = 0
                while rows := result.fetchmany(BATCH):
                    dst.execute(table.insert(), [dict(r._mapping) for r in rows])
                    n += len(rows)
                counts[table.name] = n
                out(f"  {table.name}: {n}")

            # Serial ids continue after the copied rows.
            for table in tables:
                pk = list(table.primary_key.columns)
                if len(pk) != 1 or not pk[0].autoincrement or pk[0].type.python_type is not int:
                    continue
                seq = dst.execute(
                    text("SELECT pg_get_serial_sequence(:t, :c)"), {"t": table.name, "c": pk[0].name}
                ).scalar()
                if seq:
                    dst.execute(
                        text(f'SELECT setval(:s, COALESCE((SELECT MAX("{pk[0].name}") FROM "{table.name}"), 0) + 1, false)'),
                        {"s": seq},
                    )
    finally:
        src_engine.dispose()
        dst_engine.dispose()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sqlite_path", help="path to netloom.db (stop NetLoom first)")
    parser.add_argument("postgres_url", help="postgresql+psycopg://user:pass@host:port/db")
    args = parser.parse_args(argv)
    db = Path(args.sqlite_path)
    if not db.is_file():
        print(f"ERROR: {db} does not exist", file=sys.stderr)
        return 1
    print(f"Copying {db} -> PostgreSQL")
    try:
        counts = copy_database(f"sqlite:///{db}", args.postgres_url)
    except MigrationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(f"Done: {sum(counts.values())} rows in {len(counts)} tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
