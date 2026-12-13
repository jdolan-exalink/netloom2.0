"""PostgreSQL support: database URL, leader election for HA, backups degrade to pg_dump."""
from sqlalchemy import create_engine

from app.config import Settings, settings
from app.leader import LeaderElection
from app.services import backup_service
from tests.conftest import TEST_DB_URL, engine, postgres_only


def test_database_url_defaults_to_sqlite_file(monkeypatch):
    monkeypatch.delenv("NETLOOM_DATABASE_URL", raising=False)
    s = Settings(db_path="/data/x.db")
    assert s.database_url == "sqlite:////data/x.db"
    assert s.is_sqlite


def test_database_url_from_environment(monkeypatch):
    monkeypatch.setenv("NETLOOM_DATABASE_URL", "postgresql+psycopg://u:p@db/netloom")
    s = Settings()
    assert s.database_url == "postgresql+psycopg://u:p@db/netloom"
    assert not s.is_sqlite


def test_sqlite_node_is_always_the_leader():
    election = LeaderElection(create_engine("sqlite://"))
    assert election.is_leader() is True
    assert LeaderElection(create_engine("sqlite://")).is_leader() is True  # no coordination on SQLite
    election.release()


@postgres_only
def test_only_one_postgres_node_is_leader_and_the_other_takes_over():
    other_engine = create_engine(TEST_DB_URL)
    key = 0x7E57  # a test-only key, so a running app's lock is never touched
    a, b = LeaderElection(engine, key=key), LeaderElection(other_engine, key=key)
    try:
        assert a.is_leader() is True
        assert a.is_leader() is True  # stays leader on later ticks
        assert b.is_leader() is False
        a.release()  # node A stops (or its session dies): the lock is freed
        assert b.is_leader() is True
        assert a.is_leader() is False
    finally:
        a.release()
        b.release()
        other_engine.dispose()


@postgres_only
def test_leader_steps_down_when_its_connection_is_lost():
    other_engine = create_engine(TEST_DB_URL)
    key = 0x7E58
    a, b = LeaderElection(engine, key=key), LeaderElection(other_engine, key=key)
    try:
        assert a.is_leader() is True
        a._conn.invalidate()  # the database connection dies: PostgreSQL drops the session and its lock
        assert b.is_leader() is True
        assert a.is_leader() is False
    finally:
        a.release()
        b.release()
        other_engine.dispose()


def _admin_login(client, db):
    from app.models.user import User
    from app.services.auth_service import hash_password

    db.add(User(username="admin", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False))
    db.commit()
    r = client.post("/api/auth/login", json={"username": "admin", "password": "secret123"})
    assert r.status_code == 200, r.text
    client.headers.update({"x-csrf-token": r.cookies.get("csrf_token")})


def test_panel_backups_are_refused_on_postgres(client, db, monkeypatch):
    monkeypatch.setattr(settings, "database_url_override", "postgresql+psycopg://u:p@db/netloom")
    assert backup_service.supported() is False
    _admin_login(client, db)
    info = client.get("/api/system/backup/info").json()
    assert info["supported"] is False and info["engine"] == "postgresql"
    assert "pg_dump" in info["message"]
    for r in (
        client.get("/api/system/backup/export"),
        client.post("/api/system/backup"),
        client.post("/api/system/backup/import", files={"file": ("b.zip", b"x", "application/zip")}),
    ):
        assert r.status_code == 409
        assert "pg_dump" in r.json()["detail"]


def test_backup_info_on_sqlite(client, db, monkeypatch):
    monkeypatch.setattr(settings, "database_url_override", "")
    _admin_login(client, db)
    assert client.get("/api/system/backup/info").json() == {"supported": True, "engine": "sqlite", "message": None}


def _load_migration_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "sqlite_to_postgres.py"
    spec = importlib.util.spec_from_file_location("sqlite_to_postgres", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@postgres_only
def test_sqlite_to_postgres_copies_everything_and_refuses_a_second_run(tmp_path, monkeypatch):
    import pytest
    from alembic import command
    from sqlalchemy import func, select
    from sqlalchemy.orm import sessionmaker

    from app.database import make_engine
    from app.models.group import PeerGroup
    from app.models.network import Network
    from app.models.user import User
    from app.services.auth_service import create_admin_user, create_server_config
    from tests.test_migrations import _fresh_postgres_url

    script = _load_migration_script()
    cfg = backup_service._alembic_config()

    # Source: a migrated SQLite file with some data.
    db_file = tmp_path / "netloom.db"
    monkeypatch.setattr(settings, "database_url_override", "")
    monkeypatch.setattr(settings, "db_path", str(db_file))
    command.upgrade(cfg, "head")
    src = make_engine(f"sqlite:///{db_file}")
    with sessionmaker(bind=src)() as s:
        create_server_config(s)
        create_admin_user(s)
        s.add_all([PeerGroup(name="soporte"), Network(name="Planta", subnet="10.10.10.0/24")])
        s.commit()
    src.dispose()

    # Target: an empty PostgreSQL database at the same revision.
    pg_url = _fresh_postgres_url()
    monkeypatch.setattr(settings, "database_url_override", pg_url)
    command.upgrade(cfg, "head")

    counts = script.copy_database(f"sqlite:///{db_file}", pg_url, out=lambda *_: None)
    assert counts["users"] == 1 and counts["peer_groups"] >= 1 and counts["networks"] >= 1

    dst = make_engine(pg_url)
    try:
        with sessionmaker(bind=dst)() as s:
            assert s.scalar(select(User.username)) == "admin"
            assert s.scalar(select(func.count()).select_from(Network).where(Network.name == "Planta")) == 1
            # Sequences continue after the copied ids.
            max_id = s.scalar(select(func.max(PeerGroup.id)))
            g = PeerGroup(name="nuevo")
            s.add(g)
            s.commit()
            assert g.id == max_id + 1
        with pytest.raises(script.MigrationError, match="already has data"):
            script.copy_database(f"sqlite:///{db_file}", pg_url, out=lambda *_: None)
    finally:
        dst.dispose()
