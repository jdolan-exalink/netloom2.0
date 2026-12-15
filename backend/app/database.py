from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str, **kwargs):
    """Engine for SQLite (default) or PostgreSQL (NETLOOM_DATABASE_URL)."""
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False}, **kwargs)

        # Enable WAL mode and foreign keys for SQLite
        @event.listens_for(eng, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return eng
    # Naive datetimes are stored as UTC (like SQLite's CURRENT_TIMESTAMP): pin the session time zone.
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        connect_args={"options": "-c timezone=UTC"},
        **kwargs,
    )


# Ensure data directory exists (also holds backups/markers when running on PostgreSQL)
Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)

engine = make_engine(settings.database_url, echo=settings.debug)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Session hooks that turn committed changes into real-time client events (WebSocket hints).
import app.services.client_events  # noqa: E402,F401
