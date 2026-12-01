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
