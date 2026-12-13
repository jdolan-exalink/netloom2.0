"""A fresh install runs every Alembic migration on an empty SQLite file
(or an empty PostgreSQL database when NETLOOM_TEST_DATABASE_URL is set).

Regression: several migrations used ALTER COLUMN / constraint changes without
batch mode, so `alembic upgrade head` crashed on a new installation.
"""
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.config import settings
from app.database import Base, make_engine
from tests.conftest import IS_POSTGRES, TEST_DB_URL

BACKEND = Path(__file__).resolve().parents[1]


def _fresh_postgres_url() -> str:
    """A throwaway database next to the test one (the suite's own schema must stay intact)."""
    base = make_url(TEST_DB_URL)
    name = f"{base.database}_migrations"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return base.set(database=name).render_as_string(hide_password=False)


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """(url, alembic config) for an empty database; the app settings point at it while the test runs."""
    if IS_POSTGRES:
        url = _fresh_postgres_url()
        monkeypatch.setattr(settings, "database_url_override", url)
    else:
        db_file = tmp_path / "fresh.db"
        monkeypatch.setattr(settings, "db_path", str(db_file))
        url = f"sqlite:///{db_file}"
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    engines = []

    def connect():
        eng = make_engine(url)
        engines.append(eng)
        return eng

    yield url, cfg, connect
    for eng in engines:
        eng.dispose()


def test_upgrade_head_on_empty_database(fresh_db):
    url, cfg, connect = fresh_db
    command.upgrade(cfg, "head")
    assert "alembic_version" in inspect(connect()).get_table_names()


def test_migrated_schema_matches_models(fresh_db):
    url, cfg, connect = fresh_db
    command.upgrade(cfg, "head")
    insp = inspect(connect())
    tables = set(insp.get_table_names())
    missing_tables = sorted(t for t in Base.metadata.tables if t not in tables)
    assert missing_tables == []
    missing_columns = sorted(
        f"{t.name}.{c.name}"
        for t in Base.metadata.sorted_tables
        for c in t.columns
        if c.name not in {col["name"] for col in insp.get_columns(t.name)}
    )
    assert missing_columns == []


def test_fresh_install_can_bootstrap_server_and_admin(fresh_db):
    """Regression: server_config.last_config_changed_at was NOT NULL without a default after migrating."""
    from sqlalchemy.orm import sessionmaker

    from app.models.server_config import ServerConfig
    from app.services.auth_service import create_admin_user, create_server_config

    url, cfg, connect = fresh_db
    command.upgrade(cfg, "head")
    session = sessionmaker(bind=connect())()
    create_server_config(session)
    create_admin_user(session)
    assert session.query(ServerConfig).first().last_config_changed_at is not None


def test_legacy_http_api_is_off_after_upgrade(fresh_db):
    """1.x rows had api_http_enabled=1 (cosmetic switch); 2.0 really opens 7771, so upgrades turn it off."""
    from sqlalchemy import text

    url, cfg, connect = fresh_db
    command.upgrade(cfg, "w6x7y8z9a0b1")
    eng = connect()
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO server_config (interface_name, private_key, public_key, listen_port, address, endpoint, api_http_enabled) "
            "VALUES ('wg0', 'k', 'p', 51820, '100.169.0.1/16', 'vpn.test', :on)"
        ), {"on": True})
    command.upgrade(cfg, "head")
    with eng.begin() as c:
        assert not c.execute(text("SELECT api_http_enabled FROM server_config")).scalar()


def test_existing_people_get_the_all_group_on_upgrade(fresh_db):
    """People created before the default grant must not stay without any access."""
    from sqlalchemy import text

    url, cfg, connect = fresh_db
    command.upgrade(cfg, "z9a0b1c2d3e4")
    eng = connect()
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO peer_groups (name, description, is_active) VALUES ('All', 'All peers', :t)"
        ), {"t": True})
        c.execute(text(
            "INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
            "onboarding_completed, failed_login_count, auth_source) "
            "VALUES ('juan', 'x', :t, :f, :t, :f, 0, 'local')"
        ), {"t": True, "f": False})
    command.upgrade(cfg, "head")
    with eng.begin() as c:
        rows = c.execute(text(
            "SELECT ug.user_id, g.name FROM user_groups ug JOIN peer_groups g ON g.id = ug.group_id"
        )).all()
    assert rows == [(1, "All")]
