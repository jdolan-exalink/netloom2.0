#!/usr/bin/env python3
"""Copy a NetLoom SQLite database into an empty PostgreSQL database. No superuser needed.

Usage (inside the NetLoom container, or from backend/ with the requirements installed):

    # NetLoom must be stopped so SQLite does not change meanwhile
    python scripts/sqlite_to_postgres.py /app/data/netloom.db postgresql+psycopg://netloom:pw@127.0.0.1:5432/netloom

What it does:

1. Takes a consistent copy of the SQLite file (online backup API) into a temporary
   directory and migrates the copy to this version's schema (`alembic upgrade head`).
   The original file is never written.
2. If the PostgreSQL database has no schema yet, creates it with `alembic upgrade head`
   (the same migrations as a fresh install, so constraints and indexes are identical).
3. Builds a reference schema with the migrations in a throwaway PostgreSQL schema and
   compares tables, columns, primary keys, foreign keys, unique constraints and indexes
   with the target. Any difference (drift) is an error: nothing is copied.
4. Copies every table in foreign-key order, in one transaction. Cyclic foreign keys
   (networks <-> peers, ...) are broken without disabling triggers: those nullable
   columns are inserted as NULL and filled in with UPDATEs once every row exists. So the
   user only needs to own the database (CREATE on it), not be a superuser.
5. Moves every id sequence past the copied rows, checks that every table has the same
   number of rows as the source and compares the schema again.

It refuses to run if the target already has data (other than the rows the migrations
seed: the "All" group and the Default organization).
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
import warnings
from pathlib import Path

_backend = Path(__file__).resolve().parents[1] / "backend"
# From a checkout the backend is ../backend; inside the container it is /app.
sys.path.insert(0, str(_backend if _backend.is_dir() else Path("/app")))

from sqlalchemy import create_engine, func, inspect, select, text  # noqa: E402
from sqlalchemy.schema import sort_tables_and_constraints  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table on Base.metadata)
from app.database import Base  # noqa: E402
from app.services import backup_service  # noqa: E402

BATCH = 1000


class MigrationError(RuntimeError):
    pass


# ─── helpers ──────────────────────────────────────────────────────────────────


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


def copy_plan():
    """(tables in insert order, {table name: [deferred FK column names]}).

    Foreign keys that close a cycle (or point at their own table) are deferred: their
    columns are inserted as NULL and set afterwards. They must be nullable.
    """
    tables = list(Base.metadata.tables.values())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cyclic = sort_tables_and_constraints(tables)[-1][1]
    deferred_fks = {fk for fk in cyclic if all(c.nullable for c in fk.columns)}
    for t in tables:
        for fk in t.foreign_key_constraints:
            if fk.referred_table is t and all(c.nullable for c in fk.columns):
                deferred_fks.add(fk)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ordered = sort_tables_and_constraints(tables, filter_fn=lambda fk: True if fk in deferred_fks else None)
    leftover = [fk for fk in ordered[-1][1] if fk not in deferred_fks]
    if leftover:
        names = ", ".join(f"{fk.table.name}({', '.join(c.name for c in fk.columns)})" for fk in leftover)
        raise MigrationError(f"Cyclic foreign keys on NOT NULL columns cannot be copied: {names}")
    deferred: dict[str, list[str]] = {}
    for fk in deferred_fks:
        deferred.setdefault(fk.table.name, []).extend(c.name for c in fk.columns)
    return [t for t, _ in ordered if t is not None], {k: sorted(set(v)) for k, v in deferred.items()}


# ─── schema comparison ────────────────────────────────────────────────────────


def schema_snapshot(conn, schema: str | None = None) -> dict:
    """A comparable description of every table: columns, PK, FKs, uniques, indexes."""
    insp = inspect(conn)
    out = {}
    for name in sorted(insp.get_table_names(schema=schema)):
        cols = {
            c["name"]: (str(c["type"]), bool(c["nullable"]))
            for c in insp.get_columns(name, schema=schema)
        }
        pk = tuple(insp.get_pk_constraint(name, schema=schema).get("constrained_columns") or ())
        fks = sorted(
            (
                fk.get("name") or "",
                tuple(fk["constrained_columns"]),
                fk["referred_table"],
                tuple(fk["referred_columns"]),
                (fk.get("options") or {}).get("ondelete") or "",
            )
            for fk in insp.get_foreign_keys(name, schema=schema)
        )
        uniques = sorted(
            (u.get("name") or "", tuple(u["column_names"])) for u in insp.get_unique_constraints(name, schema=schema)
        )
        indexes = sorted(
            (i.get("name") or "", tuple(str(c) for c in i["column_names"]), bool(i.get("unique")))
            for i in insp.get_indexes(name, schema=schema)
        )
        out[name] = {"columns": cols, "pk": pk, "fks": fks, "uniques": uniques, "indexes": indexes}
    return out


def schema_drift(reference: dict, actual: dict) -> list[str]:
    """Human-readable differences between two snapshots (empty: identical)."""
    problems = []
    for t in sorted(set(reference) - set(actual)):
        problems.append(f"missing table {t}")
    for t in sorted(set(actual) - set(reference)):
        problems.append(f"unexpected table {t}")
    for t in sorted(set(reference) & set(actual)):
        ref, act = reference[t], actual[t]
        for c in sorted(set(ref["columns"]) | set(act["columns"])):
            if ref["columns"].get(c) != act["columns"].get(c):
                problems.append(f"{t}.{c}: expected {ref['columns'].get(c)}, found {act['columns'].get(c)}")
        if ref["pk"] != act["pk"]:
            problems.append(f"{t}: primary key {act['pk']} (expected {ref['pk']})")
        for kind in ("fks", "uniques", "indexes"):
            missing = sorted(set(ref[kind]) - set(act[kind]))
            extra = sorted(set(act[kind]) - set(ref[kind]))
            problems += [f"{t}: missing {kind[:-1]} {m}" for m in missing]
            problems += [f"{t}: unexpected {kind[:-1]} {e}" for e in extra]
    return problems


def reference_schema(dst_engine) -> dict:
    """Run the migrations into a throwaway schema of the target database and describe it.

    Only needs CREATE on the database (the owner has it), not a superuser or CREATEDB.
    """
    name = f"netloom_schemacheck_{os.getpid()}"
    with dst_engine.connect() as conn:
        try:
            conn.execute(text(f'CREATE SCHEMA "{name}"'))
            conn.commit()
        except Exception as exc:
            raise MigrationError(
                f"Cannot create a temporary schema for the schema check ({exc.__class__.__name__}): the user "
                "needs CREATE on the database (GRANT CREATE ON DATABASE ... TO ...), or pass --skip-schema-check"
            ) from exc
        try:
            conn.execute(text(f'SET search_path TO "{name}"'))
            conn.commit()
            backup_service.alembic_upgrade(connection=conn)
            conn.commit()
            snap = schema_snapshot(conn, schema=name)
        finally:
            conn.rollback()
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
            conn.execute(text("SET search_path TO DEFAULT"))
            conn.commit()
    return snap


def check_schema(dst_engine, reference: dict, when: str) -> None:
    with dst_engine.connect() as conn:
        actual = schema_snapshot(conn)
    problems = schema_drift(reference, actual)
    if problems:
        shown = "\n  ".join(problems[:50])
        more = f"\n  ... and {len(problems) - 50} more" if len(problems) > 50 else ""
        raise MigrationError(
            f"Schema drift {when}: the PostgreSQL schema differs from a fresh `alembic upgrade head`:\n  {shown}{more}"
        )


# ─── copy ─────────────────────────────────────────────────────────────────────


def _prepare_source(sqlite_path: Path, workdir: Path, out) -> Path:
    """A consistent copy of the SQLite file, migrated to head. The original is never written."""
    copy = workdir / "source.db"
    src = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    dst = sqlite3.connect(str(copy))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    result = backup_service.integrity_check(copy)
    if result != "ok":
        raise MigrationError(f"The SQLite database is damaged (integrity_check: {result})")
    eng = create_engine(f"sqlite:///{copy}")
    try:
        with eng.connect() as conn:
            rev = _revision(conn)
    finally:
        eng.dispose()
    if rev is None:
        raise MigrationError("The SQLite file is not a NetLoom database (no alembic_version)")
    if rev not in backup_service.known_revisions():
        raise MigrationError(f"The SQLite database comes from a newer NetLoom (schema {rev})")
    if rev != backup_service.head_revision():
        out(f"  SQLite schema {rev} -> upgrading a temporary copy to head")
        backup_service.alembic_upgrade(url=f"sqlite:///{copy}")
    # PostgreSQL enforces every foreign key: report orphans here instead of a cryptic insert error.
    conn = sqlite3.connect(str(copy))
    try:
        orphans = conn.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        conn.close()
    if orphans:
        shown = ", ".join(f"{t} rowid {r} -> {p}" for t, r, p, _ in orphans[:20])
        raise MigrationError(
            f"The SQLite database has {len(orphans)} rows pointing at missing rows (PRAGMA foreign_key_check): "
            f"{shown}. Fix or delete them before migrating."
        )
    return copy


def _copy_rows(src, dst, tables, deferred, out) -> dict[str, int]:
    counts: dict[str, int] = {}
    pending_updates: dict[str, list[dict]] = {}
    src_tables = set(inspect(src).get_table_names())
    for table in tables:
        if table.name not in src_tables:
            counts[table.name] = 0
            continue
        src_cols = {c["name"] for c in inspect(src).get_columns(table.name)}
        cols = [c for c in table.columns if c.name in src_cols]
        later = [c for c in deferred.get(table.name, []) if c in src_cols]
        pk = [c.name for c in table.primary_key.columns]
        if later and not pk:
            raise MigrationError(f"{table.name} has deferred foreign keys but no primary key")
        result = src.execute(select(*cols))
        n = 0
        while rows := result.fetchmany(BATCH):
            batch = [dict(r._mapping) for r in rows]
            if later:
                for row in batch:
                    values = {c: row[c] for c in later}
                    if any(v is not None for v in values.values()):
                        pending_updates.setdefault(table.name, []).append(
                            {**{f"pk_{k}": row[k] for k in pk}, **{f"v_{c}": v for c, v in values.items()}}
                        )
                    for c in later:
                        row[c] = None
            dst.execute(table.insert(), batch)
            n += len(batch)
        counts[table.name] = n
        out(f"  {table.name}: {n}")

    # Cyclic foreign keys: every referenced row exists now.
    for name, params in pending_updates.items():
        table = Base.metadata.tables[name]
        later = [c for c in deferred[name] if f"v_{c}" in params[0]]
        pk = [c.name for c in table.primary_key.columns]
        sets = ", ".join(f'"{c}" = :v_{c}' for c in later)
        where = " AND ".join(f'"{k}" = :pk_{k}' for k in pk)
        stmt = text(f'UPDATE "{name}" SET {sets} WHERE {where}')
        for i in range(0, len(params), BATCH):
            dst.execute(stmt, params[i:i + BATCH])
        out(f"  {name}: {len(params)} rows linked ({', '.join(later)})")
    return counts


def _reset_sequences(dst, tables) -> None:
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


def copy_database(sqlite_url: str, pg_url: str, out=print, schema_check: bool = True) -> dict[str, int]:
    """Copy every model table from the SQLite database at `sqlite_url` into `pg_url`.

    Returns rows copied per table. Raises MigrationError (and copies nothing) on any problem.
    """
    if not sqlite_url.startswith("sqlite:///"):
        raise MigrationError("The source must be a sqlite:///path URL")
    sqlite_path = Path(sqlite_url[len("sqlite:///"):])
    if not sqlite_path.is_file():
        raise MigrationError(f"{sqlite_path} does not exist")
    dst_engine = create_engine(pg_url, connect_args={"options": "-c timezone=UTC"})
    if dst_engine.dialect.name != "postgresql":
        dst_engine.dispose()
        raise MigrationError("The target must be a PostgreSQL URL (postgresql+psycopg://...)")
    tables, deferred = copy_plan()
    try:
        with tempfile.TemporaryDirectory(prefix="netloom-pgmigrate-") as tmp:
            source = _prepare_source(sqlite_path, Path(tmp), out)

            with dst_engine.connect() as conn:
                dst_rev = _revision(conn)
            if dst_rev is None:
                out("  PostgreSQL has no schema: running alembic upgrade head")
                backup_service.alembic_upgrade(url=pg_url)
            elif dst_rev != backup_service.head_revision():
                raise MigrationError(
                    f"PostgreSQL is at schema {dst_rev}, this NetLoom expects {backup_service.head_revision()}: "
                    "run `alembic upgrade head` against it with this version first"
                )

            reference = None
            if schema_check:
                out("  Comparing the schema with a fresh alembic build")
                reference = reference_schema(dst_engine)
                check_schema(dst_engine, reference, "before the copy")

            src_engine = create_engine(f"sqlite:///{source}")
            try:
                with src_engine.connect() as src, dst_engine.begin() as dst:
                    for table in tables:
                        if dst.execute(select(table).limit(1)).first() is not None and not _only_migration_seed(dst, table):
                            raise MigrationError(f"Target table {table.name} already has data: refusing to overwrite")
                    for table in reversed(tables):
                        dst.execute(table.delete())  # only migration seed rows can be here (checked above)
                    counts = _copy_rows(src, dst, tables, deferred, out)
                    _reset_sequences(dst, tables)

                    # Same number of rows on both sides, before committing.
                    src_tables = set(inspect(src).get_table_names())
                    for table in tables:
                        expected = src.execute(select(func.count()).select_from(table)).scalar() \
                            if table.name in src_tables else 0
                        got = dst.execute(select(func.count()).select_from(table)).scalar()
                        if expected != got:
                            raise MigrationError(f"Row count mismatch in {table.name}: SQLite {expected}, PostgreSQL {got}")
            finally:
                src_engine.dispose()

            if reference is not None:
                check_schema(dst_engine, reference, "after the copy")
    finally:
        dst_engine.dispose()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sqlite_path", help="path to netloom.db (stop NetLoom first)")
    parser.add_argument("postgres_url", help="postgresql+psycopg://user:pass@host:port/db")
    parser.add_argument("--skip-schema-check", action="store_true",
                        help="do not compare the target schema with a fresh alembic build")
    args = parser.parse_args(argv)
    db = Path(args.sqlite_path)
    if not db.is_file():
        print(f"ERROR: {db} does not exist", file=sys.stderr)
        return 1
    print(f"Copying {db} -> PostgreSQL")
    try:
        counts = copy_database(f"sqlite:///{db.resolve()}", args.postgres_url, schema_check=not args.skip_schema_check)
    except MigrationError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(f"Done: {sum(counts.values())} rows in {len(counts)} tables, row counts verified"
          + ("" if args.skip_schema_check else ", no schema drift"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
