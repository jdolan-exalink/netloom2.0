"""A fresh install runs every Alembic migration on an empty SQLite file.

Regression: several migrations used ALTER COLUMN / constraint changes without
batch mode, so `alembic upgrade head` crashed on a new installation.
"""
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.config import settings
from app.database import Base

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    db_file = tmp_path / "fresh.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return db_file, cfg


def test_upgrade_head_on_empty_database(fresh_db):
    db_file, cfg = fresh_db
    command.upgrade(cfg, "head")
    assert db_file.exists()


def test_migrated_schema_matches_models(fresh_db):
    db_file, cfg = fresh_db
    command.upgrade(cfg, "head")
    insp = inspect(create_engine(f"sqlite:///{db_file}"))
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

    db_file, cfg = fresh_db
    command.upgrade(cfg, "head")
    session = sessionmaker(bind=create_engine(f"sqlite:///{db_file}"))()
    create_server_config(session)
    create_admin_user(session)
    assert session.query(ServerConfig).first().last_config_changed_at is not None


def test_legacy_http_api_is_off_after_upgrade(fresh_db):
    """1.x rows had api_http_enabled=1 (cosmetic switch); 2.0 really opens 7771, so upgrades turn it off."""
    from sqlalchemy import text

    db_file, cfg = fresh_db
    command.upgrade(cfg, "w6x7y8z9a0b1")
    eng = create_engine(f"sqlite:///{db_file}")
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO server_config (interface_name, private_key, public_key, listen_port, address, endpoint, api_http_enabled) "
            "VALUES ('wg0', 'k', 'p', 51820, '100.169.0.1/16', 'vpn.test', 1)"
        ))
    command.upgrade(cfg, "head")
    with eng.begin() as c:
        assert c.execute(text("SELECT api_http_enabled FROM server_config")).scalar() == 0


def test_existing_people_get_the_all_group_on_upgrade(fresh_db):
    """People created before the default grant must not stay without any access."""
    from sqlalchemy import text

    db_file, cfg = fresh_db
    command.upgrade(cfg, "z9a0b1c2d3e4")
    eng = create_engine(f"sqlite:///{db_file}")
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO peer_groups (name, description, is_active) VALUES ('All', 'All peers', 1)"
        ))
        c.execute(text(
            "INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
            "onboarding_completed, failed_login_count, auth_source) "
            "VALUES ('juan', 'x', 1, 0, 1, 0, 0, 'local')"
        ))
    command.upgrade(cfg, "head")
    with eng.begin() as c:
        rows = c.execute(text(
            "SELECT ug.user_id, g.name FROM user_groups ug JOIN peer_groups g ON g.id = ug.group_id"
        )).all()
    assert rows == [(1, "All")]
