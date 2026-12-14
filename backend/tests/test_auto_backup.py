"""Automatic daily backups: consistent snapshot, verification, rotation, status, alerts, restore check."""
import sqlite3
import tarfile
import time
from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.services import alert_service, backup_service
from app.services.alert_service import SystemState, evaluate

NOW = datetime(2026, 6, 1, 12, 0, 0)


@pytest.fixture(scope="module")
def migrated_template(tmp_path_factory):
    """Migrating takes seconds: do it once and copy the file for every test."""
    path = tmp_path_factory.mktemp("template") / "netloom.db"
    backup_service.alembic_upgrade(url=f"sqlite:///{path}")
    return path


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import wg_service

    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})  # CI has no `wg` binary
    monkeypatch.setattr(wg_service, "is_interface_up", lambda: False)
    monkeypatch.setattr(wg_service, "last_apply_error", None)


@pytest.fixture
def live(tmp_path, monkeypatch, migrated_template):
    """A migrated file database in WAL mode, a WireGuard dir, automatic backups on."""
    path = tmp_path / "data" / "netloom.db"
    path.parent.mkdir()
    wg = tmp_path / "wireguard"
    wg.mkdir()
    (wg / "wg0.conf").write_text("[Interface]\nPrivateKey = x\n")
    monkeypatch.setattr(settings, "database_url_override", "")
    monkeypatch.setattr(settings, "db_path", str(path))
    monkeypatch.setattr(settings, "wg_config_path", str(wg))
    monkeypatch.setattr(settings, "backup_enabled", True)
    monkeypatch.setattr(settings, "backup_keep", 3)
    monkeypatch.setattr(settings, "backup_schedule_hour", 3)
    import shutil

    shutil.copy(migrated_template, path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
                 "failed_login_count, auth_source) VALUES ('root', 'x', 1, 1, 0, 0, 'local')")
    conn.commit()
    yield path, conn
    conn.close()


def _ts(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi).timestamp()


def test_auto_backup_is_consistent_verified_and_recorded(live):
    path, conn = live
    conn.execute("INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
                 "failed_login_count, auth_source) VALUES ('ana', 'x', 1, 0, 0, 0, 'local')")
    conn.commit()  # still in the WAL: a plain file copy would miss it

    result = backup_service.run_auto_backup(_ts(2026, 6, 1, 3))
    assert result["ok"] is True
    assert result["file"] == "auto-20260601-030000.db"
    d = backup_service.backups_dir()
    db_file = d / result["file"]
    assert backup_service.integrity_check(db_file) == "ok"
    users = [r[0] for r in sqlite3.connect(db_file).execute("SELECT username FROM users ORDER BY 1")]
    assert users == ["ana", "root"]
    assert oct(db_file.stat().st_mode & 0o777) == "0o600"
    with tarfile.open(d / "auto-20260601-030000-wg.tar.gz") as tar:
        assert "wireguard/wg0.conf" in tar.getnames()
    assert not list(d.glob("*.partial"))
    # The copy is a single self-contained file: opening it read-only leaves no -wal/-shm behind.
    assert sqlite3.connect(db_file).execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert not [p.name for p in d.iterdir() if p.name.endswith(("-wal", "-shm"))]

    info = backup_service.auto_info(_ts(2026, 6, 1, 4))
    assert info["status"] == "ok" and info["last_file"] == result["file"]
    assert info["last_success_at"] == _ts(2026, 6, 1, 3)
    assert info["next_run_at"] == _ts(2026, 6, 2, 3)
    # The status file itself does not count as a backup for the "backup_stale" alert.
    assert backup_service.last_backup_at() == pytest.approx(db_file.stat().st_mtime, abs=5)


def test_rotation_keeps_only_the_newest_automatic_backups(live):
    d = backup_service.backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    manual = [d / "netloom_20200101_000000.db", d / "pre-deploy-20200101-000000.db", d / "before_restore_x.db"]
    for p in manual:
        p.write_bytes(b"x")
    for day in range(1, 6):
        assert backup_service.run_auto_backup(_ts(2026, 6, day, 3))["ok"]
    autos = sorted(p.name for p in d.glob("auto-*.db"))
    assert autos == ["auto-20260603-030000.db", "auto-20260604-030000.db", "auto-20260605-030000.db"]
    assert len(list(d.glob("auto-*-wg.tar.gz"))) == 3
    assert all(p.exists() for p in manual)  # never rotated

    kinds = {b["name"]: b["kind"] for b in backup_service.list_backups()}
    assert kinds["auto-20260605-030000.db"] == "auto"
    assert kinds["pre-deploy-20200101-000000.db"] == "pre-deploy"
    assert kinds["netloom_20200101_000000.db"] == "manual"
    assert kinds["before_restore_x.db"] == "before-restore"
    assert ".auto_backup.json" not in kinds


def test_schedule_daily_at_the_hour_with_catch_up(live):
    due = backup_service.auto_backup_due
    # Never succeeded: catch up right away.
    assert due(_ts(2026, 6, 1, 1)) is True
    backup_service.run_auto_backup(_ts(2026, 6, 1, 1))
    assert due(_ts(2026, 6, 1, 2, 59)) is False
    assert due(_ts(2026, 6, 1, 3)) is True  # the scheduled hour
    backup_service.run_auto_backup(_ts(2026, 6, 1, 3))
    assert due(_ts(2026, 6, 1, 23)) is False
    assert due(_ts(2026, 6, 2, 2)) is False
    assert due(_ts(2026, 6, 2, 3, 1)) is True
    # Down for days: run as soon as it is back, whatever the hour.
    assert due(_ts(2026, 6, 5, 1)) is True


def test_disabled_or_postgres_never_runs(live, monkeypatch):
    monkeypatch.setattr(settings, "backup_enabled", False)
    assert backup_service.auto_backup_due(time.time()) is False
    assert backup_service.auto_info()["status"] == "disabled"
    monkeypatch.setattr(settings, "backup_enabled", True)
    monkeypatch.setattr(settings, "database_url_override", "postgresql+psycopg://u:p@db/netloom")
    assert backup_service.auto_backup_due(time.time()) is False
    info = backup_service.auto_info()
    assert info["status"] == "unsupported" and "pg_dump" in info["message"]
    assert backup_service.run_auto_backup()["ok"] is False
    assert backup_service.auto_alert_state(time.time()) == (None, None)


def test_failure_is_recorded_and_raises_an_alert(live, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(backup_service, "snapshot", boom)
    result = backup_service.run_auto_backup(_ts(2026, 6, 1, 3))
    assert result == {"ok": False, "error": "disk full"}
    info = backup_service.auto_info(_ts(2026, 6, 1, 4))
    assert info["status"] == "failed" and info["last_error"] == "disk full"
    error, _ = backup_service.auto_alert_state(_ts(2026, 6, 1, 4))
    assert error == "disk full"
    assert not list(backup_service.backups_dir().glob("auto-*"))
    # Retries at most hourly while there is no recent success.
    assert backup_service.auto_backup_due(_ts(2026, 6, 1, 3, 30)) is False
    assert backup_service.auto_backup_due(_ts(2026, 6, 1, 4, 1)) is True

    # The next success clears the error.
    monkeypatch.undo()
    monkeypatch.setattr(settings, "database_url_override", "")
    monkeypatch.setattr(settings, "db_path", str(live[0]))
    monkeypatch.setattr(settings, "backup_enabled", True)
    assert backup_service.run_auto_backup(_ts(2026, 6, 2, 3))["ok"]
    assert backup_service.auto_alert_state(_ts(2026, 6, 2, 4))[0] is None


def test_silence_counts_from_when_the_scheduler_was_enabled(live):
    backup_service.mark_scheduler_started(_ts(2026, 6, 1))
    backup_service.mark_scheduler_started(_ts(2026, 6, 9))  # keeps the first date
    _, silence = backup_service.auto_alert_state(_ts(2026, 6, 4))
    assert silence == pytest.approx(3 * 86400)


def test_alert_rules_for_automatic_backups():
    assert evaluate(SystemState(now=NOW, auto_backup_silence=3600)) == []
    out = evaluate(SystemState(now=NOW, auto_backup_error="disk full", auto_backup_silence=3600))
    assert [(a.kind, a.severity) for a in out] == [("backup_failed", "warning")]
    assert "disk full" in out[0].message
    out = evaluate(SystemState(now=NOW, auto_backup_silence=49 * 3600))
    assert [(a.kind, a.severity) for a in out] == [("backup_failed", "warning")]
    out = evaluate(SystemState(now=NOW, auto_backup_error="x", auto_backup_silence=72 * 3600))
    assert out[0].severity == "critical"


def test_collect_state_reports_the_automatic_backup_failure(live, db, monkeypatch):
    monkeypatch.setattr(backup_service, "snapshot", lambda *a, **k: (_ for _ in ()).throw(OSError("ro fs")))
    backup_service.run_auto_backup()
    state = alert_service.collect_state(db)
    assert state.auto_backup_error == "ro fs"
    assert "backup_failed" in {a.kind for a in evaluate(state)}


def test_verify_backup_migrates_a_copy_and_counts_rows(live, tmp_path):
    path, _ = live
    result = backup_service.run_auto_backup()
    backup_file = backup_service.backups_dir() / result["file"]
    before = backup_file.read_bytes()
    report = backup_service.verify_backup(backup_file)
    assert report["integrity"] == "ok"
    assert report["revision_after"] == backup_service.head_revision()
    assert report["tables"]["users"] == 1
    assert backup_file.read_bytes() == before  # the backup itself is never touched

    # An old-schema backup is migrated (on the copy) to head.
    old = tmp_path / "old.db"
    backup_service.alembic_upgrade(url=f"sqlite:///{old}", revision="b1c2d3e4f5a7")
    report = backup_service.verify_backup(old)
    assert report["revision_before"] == "b1c2d3e4f5a7"
    assert report["revision_after"] == backup_service.head_revision()

    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database")
    with pytest.raises(backup_service.BackupError):
        backup_service.verify_backup(bad)


def test_verify_backup_script(live, capsys):
    import importlib.util
    from pathlib import Path

    result = backup_service.run_auto_backup()
    script = Path(__file__).resolve().parents[2] / "scripts" / "verify_backup.py"
    spec = importlib.util.spec_from_file_location("verify_backup", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main([str(backup_service.backups_dir() / result["file"])]) == 0
    out = capsys.readouterr().out
    assert "RESTORABLE" in out and "users" in out
    assert module.main([str(live[0].parent / "missing.db")]) == 1


def test_backup_info_api_lists_auto_backups(live, client, db):
    from tests.test_postgres_support import _admin_login

    backup_service.run_auto_backup()
    _admin_login(client, db)
    info = client.get("/api/system/backup/info").json()
    assert info["supported"] is True
    assert info["auto"]["enabled"] is True and info["auto"]["schedule_hour"] == 3 and info["auto"]["keep"] == 3
    assert info["auto"]["status"] == "ok"
    assert any(b["kind"] == "auto" and b["name"].endswith(".db") for b in info["backups"])


def test_health_reports_leadership(client):
    body = client.get("/api/system/health").json()
    assert body["leader"] is True  # SQLite: always the leader
