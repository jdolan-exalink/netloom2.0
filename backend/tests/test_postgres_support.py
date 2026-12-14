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
    info = client.get("/api/system/backup/info").json()
    assert {k: info[k] for k in ("supported", "engine", "message")} == {"supported": True, "engine": "sqlite", "message": None}
    assert {"enabled", "status", "schedule_hour", "keep", "next_run_at"} <= set(info["auto"])
    assert isinstance(info["backups"], list)


def _load_migration_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "sqlite_to_postgres.py"
    spec = importlib.util.spec_from_file_location("sqlite_to_postgres", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _non_superuser_database(role: str) -> str:
    """A fresh database owned by a plain role (no SUPERUSER, no CREATEDB): what a real
    managed PostgreSQL gives NetLoom. Returns its URL."""
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    base = make_url(TEST_DB_URL)
    name = f"{base.database}_{role}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        conn.execute(text(f"CREATE ROLE \"{role}\" LOGIN PASSWORD 'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE"))
        conn.execute(text(f'CREATE DATABASE "{name}" OWNER "{role}"'))
    admin.dispose()
    return base.set(database=name, username=role, password="pw").render_as_string(hide_password=False)


def _drop_non_superuser_database(role: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    base = make_url(TEST_DB_URL)
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{base.database}_{role}" WITH (FORCE)'))
        conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
    admin.dispose()


def _populated_sqlite(path, monkeypatch):
    """A migrated SQLite file with fixtures that exercise the cyclic FKs (networks <-> peers)."""
    from sqlalchemy.orm import sessionmaker

    from app.database import make_engine
    from app.models.group import PeerGroup
    from app.models.network import Network
    from app.models.peer import Peer
    from app.services.auth_service import create_admin_user, create_server_config

    monkeypatch.setattr(settings, "database_url_override", "")
    monkeypatch.setattr(settings, "db_path", str(path))
    backup_service.alembic_upgrade(url=f"sqlite:///{path}")
    src = make_engine(f"sqlite:///{path}")
    with sessionmaker(bind=src)() as s:
        create_server_config(s)
        create_admin_user(s)
        net = Network(name="Planta", subnet="10.10.10.0/24")
        s.add_all([PeerGroup(name="soporte"), net])
        s.flush()
        site = Peer(name="sucursal", peer_type="branch_office", private_key="k", public_key="pub-site",
                    assigned_ip="100.169.0.10/32", network_id=net.id)
        laptop = Peer(name="laptop", peer_type="roadwarrior", private_key="k2", public_key="pub-laptop",
                      assigned_ip="100.169.0.11/32")
        s.add_all([site, laptop])
        s.flush()
        net.peer_id = site.id  # networks.peer_id -> peers and peers.network_id -> networks: a cycle
        s.commit()
    src.dispose()


@postgres_only
def test_sqlite_to_postgres_without_superuser_matches_a_fresh_alembic_schema(tmp_path, monkeypatch):
    import pytest
    from sqlalchemy import func, select
    from sqlalchemy.orm import sessionmaker

    from app.database import make_engine
    from app.models.group import PeerGroup
    from app.models.network import Network
    from app.models.peer import Peer
    from app.models.user import User

    script = _load_migration_script()
    db_file = tmp_path / "netloom.db"
    _populated_sqlite(db_file, monkeypatch)
    before = db_file.read_bytes()

    role = "netloom_migrator"
    pg_url = _non_superuser_database(role)
    try:
        # Empty target: the script creates the schema itself with alembic.
        counts = script.copy_database(f"sqlite:///{db_file}", pg_url, out=lambda *_: None)
        assert counts["users"] == 1 and counts["peers"] == 2 and counts["networks"] == 1
        assert db_file.read_bytes() == before  # the source is never written

        dst = make_engine(pg_url)
        try:
            with sessionmaker(bind=dst)() as s:
                assert s.scalar(select(User.username)) == "admin"
                net = s.scalar(select(Network).where(Network.name == "Planta"))
                site = s.scalar(select(Peer).where(Peer.name == "sucursal"))
                assert net.peer_id == site.id and site.network_id == net.id  # cyclic FKs restored
                # Sequences continue after the copied ids.
                max_id = s.scalar(select(func.max(PeerGroup.id)))
                g = PeerGroup(name="nuevo")
                s.add(g)
                s.commit()
                assert g.id == max_id + 1
            with dst.connect() as conn:
                assert not conn.execute(select(func.count()).select_from(
                    __import__("sqlalchemy").text("pg_namespace WHERE nspname LIKE 'netloom_schemacheck%'")
                )).scalar()  # the throwaway reference schema is gone
                # The role really is not a superuser.
                assert conn.exec_driver_sql("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").scalar() is False
        finally:
            dst.dispose()

        with pytest.raises(script.MigrationError, match="already has data"):
            script.copy_database(f"sqlite:///{db_file}", pg_url, out=lambda *_: None)
    finally:
        _drop_non_superuser_database(role)


@postgres_only
def test_sqlite_to_postgres_reports_schema_drift(tmp_path, monkeypatch):
    import pytest

    from app.database import make_engine

    script = _load_migration_script()
    db_file = tmp_path / "netloom.db"
    _populated_sqlite(db_file, monkeypatch)
    role = "netloom_drift"
    pg_url = _non_superuser_database(role)
    try:
        backup_service.alembic_upgrade(url=pg_url)
        dst = make_engine(pg_url)
        with dst.begin() as conn:
            # What an old create_all()-built database looks like: a unique constraint is missing.
            conn.exec_driver_sql("ALTER TABLE peer_network_access DROP CONSTRAINT uq_peer_network_access")
        dst.dispose()
        with pytest.raises(script.MigrationError, match=r"Schema drift(.|\n)*peer_network_access: missing unique"):
            script.copy_database(f"sqlite:///{db_file}", pg_url, out=lambda *_: None)
    finally:
        _drop_non_superuser_database(role)


def test_copy_plan_breaks_the_cycles_with_nullable_columns_only():
    script = _load_migration_script()
    tables, deferred = script.copy_plan()
    names = [t.name for t in tables]
    assert names.index("organizations") < names.index("networks") < names.index("peers")
    assert "peer_id" in deferred["networks"] and "network_id" in deferred["peers"]
    from app.database import Base

    for table, cols in deferred.items():
        assert all(Base.metadata.tables[table].c[c].nullable for c in cols)


def test_schema_drift_comparison():
    script = _load_migration_script()
    ref = {"t": {"columns": {"id": ("INTEGER", False)}, "pk": ("id",), "fks": [], "uniques": [("t_x_key", ("x",))], "indexes": []}}
    assert script.schema_drift(ref, ref) == []
    actual = {"t": {**ref["t"], "uniques": []}, "extra": ref["t"]}
    problems = script.schema_drift(ref, actual)
    assert "unexpected table extra" in problems
    assert any("missing unique" in p for p in problems)


def test_bootstrap_lock_is_a_no_op_on_sqlite():
    from app.leader import bootstrap_lock

    with bootstrap_lock(create_engine("sqlite://")):
        pass


@postgres_only
def test_bootstrap_lock_serializes_nodes():
    import threading

    from app.leader import bootstrap_lock

    other_engine = create_engine(TEST_DB_URL)
    entered = threading.Event()
    try:
        with bootstrap_lock(engine):
            def second_node():
                with bootstrap_lock(other_engine):
                    entered.set()

            t = threading.Thread(target=second_node, daemon=True)
            t.start()
            assert not entered.wait(1.0)  # the second node waits while the first one seeds
        assert entered.wait(10)
        t.join(10)
    finally:
        other_engine.dispose()
