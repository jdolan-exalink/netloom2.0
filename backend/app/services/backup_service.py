"""Consistent SQLite backups and safe restores.

The database runs in WAL mode, so copying the .db file can miss recent writes or
catch a half-written page. SQLite's online backup API copies a consistent
snapshot, and restoring through the same API writes into the live database under
SQLite's own locks instead of overwriting the file under open connections.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tarfile
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta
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
        times = [
            p.stat().st_mtime for p in d.iterdir()
            # the scheduler's status file and half-written snapshots are not backups
            if p.is_file() and not p.name.startswith((AUTO_STATUS_FILE, ".auto-")) and not p.name.endswith(".partial")
        ]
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
        # The copy inherits WAL mode; make it a single self-contained file so opening it
        # later (integrity check, restore) never leaves -wal/-shm files next to it.
        dst.execute("PRAGMA journal_mode=DELETE")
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


# ─── Alembic against an arbitrary database ────────────────────────────────────


def alembic_upgrade(url: str | None = None, connection=None, revision: str = "head") -> None:
    """`alembic upgrade` against `url` (or an open `connection`) instead of the app's database."""
    from alembic import command

    cfg = _alembic_config()
    if connection is not None:
        cfg.attributes["connection"] = connection
    elif url is not None:
        cfg.attributes["url"] = url
    command.upgrade(cfg, revision)


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


# ─── Restore check ────────────────────────────────────────────────────────────


def integrity_check(path: Path) -> str:
    """'ok' or SQLite's first complaint. Opens read-only: never touches the file."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()


def _row_counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        conn.close()


def _revision_of(path: Path) -> str | None:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def verify_backup(path: Path) -> dict:
    """Prove that a backup can be restored, without touching it or the live database.

    Copies the file into a temporary directory (through the backup API: a WAL-mode
    file is read consistently), runs `PRAGMA integrity_check`, migrates the copy with
    `alembic upgrade head` and counts the rows of every table. Raises BackupError if
    any step fails; returns a report otherwise.
    """
    path = Path(path)
    if not path.is_file():
        raise BackupError(f"{path} does not exist")
    with open(path, "rb") as f:
        if f.read(16) != SQLITE_MAGIC:
            raise BackupError(f"{path} is not a SQLite database")
    with tempfile.TemporaryDirectory(prefix="netloom-verify-") as tmp:
        copy = Path(tmp) / "netloom.db"
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        dst = sqlite3.connect(str(copy))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        integrity = integrity_check(copy)
        if integrity != "ok":
            raise BackupError(f"integrity_check failed: {integrity}")
        revision_before = _revision_of(copy)
        if revision_before is None:
            raise BackupError("not a NetLoom database (no alembic_version)")
        if revision_before not in known_revisions():
            raise BackupError(f"made by a newer NetLoom (schema {revision_before})")
        try:
            alembic_upgrade(url=f"sqlite:///{copy}")
        except Exception as exc:  # noqa: BLE001
            raise BackupError(f"alembic upgrade head failed on the copy: {exc}") from exc
        integrity_after = integrity_check(copy)
        if integrity_after != "ok":
            raise BackupError(f"integrity_check failed after the upgrade: {integrity_after}")
        return {
            "file": str(path),
            "size": path.stat().st_size,
            "integrity": integrity,
            "revision_before": revision_before,
            "revision_after": _revision_of(copy),
            "tables": _row_counts(copy),
        }


# ─── Automatic daily backups ──────────────────────────────────────────────────

AUTO_PREFIX = "auto-"
AUTO_STATUS_FILE = ".auto_backup.json"
AUTO_CATCH_UP_AFTER = 25 * 3600  # no success for this long: run now instead of waiting for the hour
AUTO_RETRY_AFTER = 3600  # ... but at most one attempt per hour
AUTO_MAX_SILENCE = 48 * 3600  # alert when no automatic backup succeeded for this long

_auto_lock = threading.Lock()


def _status_path() -> Path:
    return backups_dir() / AUTO_STATUS_FILE


def auto_status() -> dict:
    """What the scheduler remembers: last success/failure (epoch seconds), last file, last error."""
    try:
        data = json.loads(_status_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_status(data: dict) -> None:
    d = backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (AUTO_STATUS_FILE + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
    os.replace(tmp, _status_path())


def mark_scheduler_started(now: float | None = None) -> None:
    """Remember when automatic backups were first enabled (the 48 h alert counts from there)."""
    if not supported() or not settings.backup_enabled:
        return
    status = auto_status()
    if "enabled_since" not in status:
        status["enabled_since"] = now if now is not None else time.time()
        try:
            _save_status(status)
        except OSError:
            pass


def _scheduled_at(now: float) -> float:
    """Epoch of today's scheduled run (local time)."""
    local = datetime.fromtimestamp(now)
    return local.replace(hour=settings.backup_schedule_hour, minute=0, second=0, microsecond=0).timestamp()


def next_run_at(now: float | None = None) -> float | None:
    if not supported() or not settings.backup_enabled:
        return None
    now = now if now is not None else time.time()
    if auto_backup_due(now):
        return now
    today = _scheduled_at(now)
    if now < today:
        return today
    return (datetime.fromtimestamp(today) + timedelta(days=1)).timestamp()


def auto_backup_due(now: float) -> bool:
    """Once a day at the scheduled hour; also right away (hourly retries) if the last success is old."""
    if not supported() or not settings.backup_enabled:
        return False
    status = auto_status()
    last_success = status.get("last_success_at")
    last_attempt = max(last_success or 0, status.get("last_failure_at") or 0)
    today = _scheduled_at(now)
    if now >= today and last_attempt < today:
        return True
    if (last_success is None or now - last_success > AUTO_CATCH_UP_AFTER) and now - last_attempt > AUTO_RETRY_AFTER:
        return True
    return False


def _tar_wireguard(dest: Path) -> Path | None:
    src = Path(settings.wg_config_path)
    if not src.is_dir():
        return None
    with tarfile.open(dest, "w:gz") as tar:
        tar.add(str(src), arcname=src.name or "wireguard")
    return dest


def _restrict(path: Path) -> None:
    """Backups hold private keys and secrets: owner-only."""
    try:
        path.chmod(0o600)
    except OSError:
        pass


def rotate(keep: int | None = None) -> list[str]:
    """Delete automatic backups beyond the newest `keep`. Never touches manual/pre-deploy files."""
    keep = settings.backup_keep if keep is None else keep
    d = backups_dir()
    pattern = re.compile(r"^auto-(\d{8}-\d{6})(\.db|-wg\.tar\.gz)$")
    stamps: dict[str, list[Path]] = {}
    try:
        for p in d.iterdir():
            m = pattern.match(p.name)
            if m and p.is_file():
                stamps.setdefault(m.group(1), []).append(p)
    except OSError:
        return []
    removed = []
    for stamp in sorted(stamps, reverse=True)[max(1, keep):]:
        for p in stamps[stamp]:
            try:
                p.unlink()
                removed.append(p.name)
            except OSError:
                pass
    return removed


def run_auto_backup(now: float | None = None) -> dict:
    """One automatic backup: consistent snapshot + integrity check + WireGuard tarball + rotation.

    Records the outcome in data/backups/.auto_backup.json and returns it. Never raises.
    """
    log = logging.getLogger(__name__)
    if not supported():
        return {"ok": False, "error": UNSUPPORTED_MESSAGE}
    with _auto_lock:
        now = now if now is not None else time.time()
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        d = backups_dir()
        db_file = d / f"{AUTO_PREFIX}{stamp}.db"
        wg_file = d / f"{AUTO_PREFIX}{stamp}-wg.tar.gz"
        status = auto_status()
        try:
            d.mkdir(parents=True, exist_ok=True)
            partial = d / f".{db_file.name}.partial"
            snapshot(partial)
            result = integrity_check(partial)
            if result != "ok":
                partial.unlink(missing_ok=True)
                raise BackupError(f"integrity_check: {result}")
            partial.rename(db_file)
            for leftover in d.glob(".auto-*.partial-*"):
                leftover.unlink(missing_ok=True)
            _restrict(db_file)
            wg = _tar_wireguard(wg_file)
            if wg:
                _restrict(wg)
            removed = rotate()
        except Exception as exc:  # noqa: BLE001
            log.exception("Automatic backup failed")
            status.update(last_failure_at=now, last_error=str(exc)[:500])
            try:
                _save_status(status)
            except OSError:
                pass
            return {"ok": False, "error": str(exc)}
        status.update(last_success_at=now, last_file=db_file.name, last_wg_file=wg.name if wg else None,
                      last_error=None)
        status.pop("last_failure_at", None)
        try:
            _save_status(status)
        except OSError:
            log.warning("Could not record the automatic backup status", exc_info=True)
        log.info("Automatic backup written: %s (removed %d old)", db_file.name, len(removed))
        return {"ok": True, "file": db_file.name, "wg_file": wg.name if wg else None, "removed": removed}


def _kind(name: str) -> str:
    if name.startswith(AUTO_PREFIX):
        return "auto"
    if name.startswith("pre-deploy"):
        return "pre-deploy"
    if name.startswith("before_restore"):
        return "before-restore"
    return "manual"


def list_backups() -> list[dict]:
    """Backup files on the server (newest first): automatic, manual, pre-deploy, safety copies."""
    d = backups_dir()
    out = []
    try:
        entries = list(d.iterdir())
    except OSError:
        return []
    for p in entries:
        if p.name.startswith(".") or not p.is_file():
            continue
        if not (p.name.endswith(".db") or p.name.endswith(".tar.gz") or p.name.endswith(".zip")):
            continue
        st = p.stat()
        out.append({"name": p.name, "size": st.st_size, "modified_at": st.st_mtime, "kind": _kind(p.name)})
    out.sort(key=lambda b: b["modified_at"], reverse=True)
    return out


def auto_info(now: float | None = None) -> dict:
    status = auto_status()
    if not supported():
        return {
            "enabled": False, "status": "unsupported", "schedule_hour": settings.backup_schedule_hour,
            "keep": settings.backup_keep,
            "message": "PostgreSQL: use pg_dump (docs/BACKUPS.md, docs/POSTGRES-HA.md).",
        }
    last_success = status.get("last_success_at")
    last_failure = status.get("last_failure_at")
    if not settings.backup_enabled:
        state = "disabled"
    elif last_failure and (not last_success or last_failure > last_success):
        state = "failed"
    elif last_success:
        state = "ok"
    else:
        state = "pending"
    return {
        "enabled": settings.backup_enabled,
        "status": state,
        "schedule_hour": settings.backup_schedule_hour,
        "keep": settings.backup_keep,
        "last_success_at": last_success,
        "last_failure_at": last_failure,
        "last_error": status.get("last_error"),
        "last_file": status.get("last_file"),
        "next_run_at": next_run_at(now),
        "message": None,
    }


def auto_alert_state(now: float) -> tuple[str | None, float | None]:
    """(last error if the newest attempt failed, seconds since the last success or since enabled).

    (None, None) when automatic backups are off or unsupported.
    """
    if not supported() or not settings.backup_enabled:
        return None, None
    status = auto_status()
    last_success = status.get("last_success_at")
    last_failure = status.get("last_failure_at")
    error = None
    if last_failure and (not last_success or last_failure > last_success):
        error = status.get("last_error") or "error"
    since = last_success or status.get("enabled_since")
    return error, (now - since) if since else None
