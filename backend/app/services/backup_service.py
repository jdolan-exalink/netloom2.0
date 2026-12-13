"""Consistent SQLite backups and safe restores.

The database runs in WAL mode, so copying the .db file can miss recent writes or
catch a half-written page. SQLite's online backup API copies a consistent
snapshot, and restoring through the same API writes into the live database under
SQLite's own locks instead of overwriting the file under open connections.
"""
from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from pathlib import Path

from app.config import settings

DB_MEMBER = "netloom.db"
ENV_MEMBER = ".env"
MAX_DB_BYTES = 2 * 1024**3  # refuse absurd archives (zip bombs)
REQUIRED_TABLES = {"server_config", "users", "peers", "alembic_version"}
SQLITE_MAGIC = b"SQLite format 3\x00"


class BackupError(ValueError):
    pass


UNSUPPORTED_MESSAGE = (
    "NetLoom usa PostgreSQL: los respaldos desde el panel solo existen con SQLite. "
    "Usá pg_dump / pg_restore (ver docs/POSTGRES-HA.md)."
)


def supported() -> bool:
    """Backups/restores here are SQLite file snapshots; on PostgreSQL use pg_dump instead."""
    return settings.is_sqlite


def db_path() -> Path:
    return Path(settings.db_path)


EXPORT_MARKER = ".last_export"


def backups_dir() -> Path:
    return db_path().parent / "backups"


def mark_exported() -> None:
    """Remember when a backup was last downloaded (exports are not kept on the server)."""
    try:
        d = backups_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / EXPORT_MARKER).touch()
    except OSError:
        pass


def last_backup_at() -> float | None:
    """Epoch seconds of the newest backup (server-side snapshot or downloaded export), or None."""
    d = backups_dir()
    try:
        times = [p.stat().st_mtime for p in d.iterdir() if p.is_file()]
    except OSError:
        return None
    return max(times) if times else None


def snapshot(dest: Path, source: Path | None = None) -> Path:
    """Write a consistent copy of the live database to `dest`."""
    source = source or db_path()
    if not source.exists():
        raise FileNotFoundError("Database file not found")
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def build_export(env_path: Path = Path("./.env")) -> bytes:
    """A zip with a consistent database snapshot and, if present, the .env file."""
    with tempfile.TemporaryDirectory() as tmp:
        snap = snapshot(Path(tmp) / DB_MEMBER)
        out = Path(tmp) / "backup.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap, DB_MEMBER)
            if env_path.exists():
                zf.write(env_path, ENV_MEMBER)
        return out.read_bytes()


def known_revisions() -> set[str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_alembic_config())
    return {rev.revision for rev in script.walk_revisions()}


def _alembic_config():
    from alembic.config import Config

    backend = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    return cfg


def validate(candidate: Path) -> str:
    """Check that `candidate` is a NetLoom database this version can migrate. Returns its revision."""
    with open(candidate, "rb") as f:
        if f.read(16) != SQLITE_MAGIC:
            raise BackupError("El archivo netloom.db del backup no es una base SQLite")
    conn = sqlite3.connect(f"file:{candidate}?mode=ro", uri=True)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("La base del backup está dañada (integrity_check)")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = REQUIRED_TABLES - tables
        if missing:
            raise BackupError(f"El backup no es de NetLoom: faltan tablas {sorted(missing)}")
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    finally:
        conn.close()
    if not row:
        raise BackupError("El backup no tiene versión de esquema")
    if row[0] not in known_revisions():
        raise BackupError(f"El backup es de una versión más nueva de NetLoom (esquema {row[0]})")
    return row[0]


def extract_database(archive: Path, workdir: Path) -> Path:
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise BackupError("El archivo no es un .zip válido") from exc
    with zf:
        try:
            info = zf.getinfo(DB_MEMBER)
        except KeyError as exc:
            raise BackupError("El .zip no contiene netloom.db") from exc
        if info.file_size > MAX_DB_BYTES:
            raise BackupError("La base del backup es demasiado grande")
        out = workdir / DB_MEMBER
        with zf.open(info) as src, open(out, "wb") as dst:
            copied = 0
            while chunk := src.read(1024 * 1024):
                copied += len(chunk)
                if copied > MAX_DB_BYTES:
                    raise BackupError("La base del backup es demasiado grande")
                dst.write(chunk)
        return out


def restore(archive: Path) -> str:
    """Validate the archive, keep a safety copy of the current database, restore, migrate.

    Returns the path of the safety copy. The .env inside the archive is never
    written: environment variables are restored by hand.
    """
    from alembic import command

    from app.database import engine

    live = db_path()
    with tempfile.TemporaryDirectory() as tmp:
        candidate = extract_database(archive, Path(tmp))
        validate(candidate)

        safety = live.parent / "backups"
        safety.mkdir(parents=True, exist_ok=True)
        from datetime import datetime
        before = safety / f"before_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        if live.exists():
            snapshot(before, live)

        engine.dispose()  # drop pooled connections before the pages change underneath them
        src = sqlite3.connect(str(candidate))
        dst = sqlite3.connect(str(live), timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        engine.dispose()

    command.upgrade(_alembic_config(), "head")
    return str(before)
