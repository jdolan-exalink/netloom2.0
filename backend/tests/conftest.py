import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from contextlib import asynccontextmanager

from app.database import Base, get_db, make_engine
from app.main import app
import app.models as _models  # noqa: F401,E402  (registers every table on Base.metadata)

# Set NETLOOM_TEST_DATABASE_URL (e.g. postgresql+psycopg://postgres:pw@127.0.0.1:5432/netloom_test)
# to run the suite against PostgreSQL. The database is wiped: never point it at real data.
TEST_DB_URL = os.environ.get("NETLOOM_TEST_DATABASE_URL") or "sqlite:///:memory:"
IS_POSTGRES = not TEST_DB_URL.startswith("sqlite")

if IS_POSTGRES:
    engine = make_engine(TEST_DB_URL)
else:
    engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

sqlite_only = pytest.mark.skipif(IS_POSTGRES, reason="SQLite-specific behaviour")
postgres_only = pytest.mark.skipif(not IS_POSTGRES, reason="needs NETLOOM_TEST_DATABASE_URL (PostgreSQL)")

_pg_schema_ready = False


def _reset_postgres_schema() -> None:
    """Create the schema once per run; every test then starts from empty tables."""
    global _pg_schema_ready
    if not _pg_schema_ready:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        Base.metadata.create_all(bind=engine)
        _pg_schema_ready = True


def _empty_postgres_tables() -> None:
    """DELETE (not TRUNCATE: it rewrites files and is ~100x slower on tiny tables) and restart ids at 1."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        # Cyclic FKs (networks <-> peers) would make a plain DELETE order fail; skip FK triggers.
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
        conn.execute(text(
            "SELECT setval(s.oid, 1, false) FROM pg_class s WHERE s.relkind = 'S' "
            "AND s.relnamespace = 'public'::regnamespace"
        ))
        # Every test starts with the Default organization (id 1), like a migrated database.
        from app.models.organization import ensure_default_org
        ensure_default_org(conn)


@pytest.fixture(scope="function")
def db():
    if IS_POSTGRES:
        _reset_postgres_schema()
    else:
        Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        if IS_POSTGRES:
            _empty_postgres_tables()
        else:
            Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def client(db, monkeypatch):
    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    @asynccontextmanager
    async def test_lifespan(app):
        yield
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def default_test_admins_are_superadmins():
    """Dashboard accounts that tests create without saying otherwise administer everything,
    like every account that existed before multitenancy (the migration marks them superadmin).
    Multitenancy tests pass is_superadmin=False explicitly for organization admins."""
    from sqlalchemy import event

    from app.models.user import User

    def before_insert(mapper, connection, target):  # noqa: ARG001
        if target.is_superadmin is None and target.is_admin and (target.org_id in (None, 1)) \
                and (target.role in (None, "admin", "operator", "viewer")):
            target.is_superadmin = True

    event.listen(User, "before_insert", before_insert)
    yield
    event.remove(User, "before_insert", before_insert)


@pytest.fixture(autouse=True)
def reset_login_rate_limit():
    """The login rate limiter is process-wide; start every test with a clean slate."""
    from app.middleware import rate_limit

    with rate_limit._lock:
        rate_limit._attempts.clear()
        rate_limit._blocked.clear()
    yield
