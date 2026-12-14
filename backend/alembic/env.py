from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.database import Base
from app.config import settings
from app.models import *  # noqa: F401,F403 — ensure all models are registered

config = context.config
# Callers may migrate another database than the app's: pass `connection` (an open SQLAlchemy
# connection) or `url` in config.attributes (see app.services.backup_service.alembic_upgrade).
_url = config.attributes.get("url") or settings.database_url
config.set_main_option("sqlalchemy.url", _url.replace("%", "%%"))
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
    )
    with context.begin_transaction():
        if connection.dialect.name == "postgresql":
            # Two nodes starting at once (HA) must not run the same migration concurrently:
            # the second waits here and then finds the schema already at head.
            connection.exec_driver_sql("SELECT pg_advisory_xact_lock(4992063794)")
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    connect_args = {}
    if not _url.startswith("sqlite"):
        # Same session time zone as the app engine: CURRENT_TIMESTAMP backfills land in UTC.
        connect_args["options"] = "-c timezone=UTC"
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )
    with connectable.connect() as connection:
        _run(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
