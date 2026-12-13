"""Backups are consistent snapshots; restores are validated; the AD key uses a KDF."""
import base64
import sqlite3
import zipfile

import pytest
from cryptography.fernet import Fernet

from app.config import settings
from app.models.server_config import ServerConfig
from app.services import ad_service, backup_service
from app.utils import secret_box


@pytest.fixture
def live_db(tmp_path, monkeypatch):
    """A file database at the current schema head, in WAL mode like production."""
    path = tmp_path / "netloom.db"
    monkeypatch.setattr(settings, "db_path", str(path))
    from alembic import command
    command.upgrade(backup_service._alembic_config(), "head")
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
                 "failed_login_count, auth_source) VALUES ('root', 'x', 1, 1, 0, 0, 'local')")
    conn.commit()
    return path, conn


def _users(path):
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT username FROM users ORDER BY username")]
    finally:
        conn.close()


def test_snapshot_includes_writes_still_in_the_wal(live_db, tmp_path):
    path, conn = live_db
    conn.execute("INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
                 "failed_login_count, auth_source) VALUES ('ana', 'x', 1, 0, 0, 0, 'local')")
    conn.commit()  # lives in netloom.db-wal until a checkpoint; a plain file copy would miss it
    snap = backup_service.snapshot(tmp_path / "snap.db")
    assert _users(snap) == ["ana", "root"]


def test_export_then_restore_round_trip(live_db, tmp_path):
    path, conn = live_db
    archive = tmp_path / "b.zip"
    archive.write_bytes(backup_service.build_export(env_path=tmp_path / "missing.env"))
    conn.execute("DELETE FROM users")
    conn.commit()
    conn.close()
    assert _users(path) == []

    safety = backup_service.restore(archive)
    assert _users(path) == ["root"]
    assert _users(safety) == []  # the database as it was before the restore is kept


def _zip(tmp_path, name, data):
    archive = tmp_path / "x.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(name, data)
    return archive


def test_restore_refuses_files_that_are_not_netloom_backups(live_db, tmp_path):
    with pytest.raises(backup_service.BackupError, match="SQLite"):
        backup_service.restore(_zip(tmp_path, "netloom.db", b"not a database"))
    with pytest.raises(backup_service.BackupError, match="netloom.db"):
        backup_service.restore(_zip(tmp_path, "other.db", b""))
    other = tmp_path / "other.sqlite"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.commit()
    with pytest.raises(backup_service.BackupError, match="faltan tablas"):
        backup_service.restore(_zip(tmp_path, "netloom.db", other.read_bytes()))
    assert _users(live_db[0]) == ["root"]  # nothing was touched


def test_restore_refuses_a_newer_schema(live_db, tmp_path):
    path, conn = live_db
    snap = backup_service.snapshot(tmp_path / "newer.db")
    c = sqlite3.connect(snap)
    c.execute("UPDATE alembic_version SET version_num = 'ffffffffffff'")
    c.commit()
    c.close()
    with pytest.raises(backup_service.BackupError, match="más nueva"):
        backup_service.restore(_zip(tmp_path, "netloom.db", snap.read_bytes()))


def test_restore_never_writes_the_env_file(live_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    archive = tmp_path / "with-env.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.write(backup_service.snapshot(tmp_path / "s.db"), "netloom.db")
        zf.writestr(".env", "NETLOOM_SECRET_KEY=attacker")
    backup_service.restore(archive)
    assert not (tmp_path / ".env").exists()


def test_ad_password_uses_a_derived_key():
    token = ad_service._encrypt_password("bind-secret")
    assert ad_service._decrypt_password(token) == "bind-secret"
    assert secret_box.decrypt(token, purpose=secret_box.AD_BIND) == "bind-secret"
    with pytest.raises(secret_box.SecretUnavailable):
        secret_box.decrypt(token)  # router key cannot read it


def test_legacy_ad_password_is_re_encrypted_on_startup(db):
    legacy_key = base64.urlsafe_b64encode(settings.secret_key.encode()[:32].ljust(32, b"0"))
    old = Fernet(legacy_key).encrypt(b"bind-secret").decode()
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn", ad_bind_password=old))
    db.commit()
    assert ad_service._decrypt_password(old) == "bind-secret"  # still readable meanwhile

    assert ad_service.upgrade_stored_bind_password(db) is True
    stored = db.query(ServerConfig).one().ad_bind_password
    assert stored != old
    assert secret_box.decrypt(stored, purpose=secret_box.AD_BIND) == "bind-secret"
    assert ad_service.upgrade_stored_bind_password(db) is False
