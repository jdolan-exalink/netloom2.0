"""Organizations (tenants). Row id=1 is the "Default" organization: every row that existed
before multitenancy belongs to it, and inserts that do not say otherwise land in it.
See docs/MULTITENANT.md.
"""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, event, func, insert, select, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

DEFAULT_ORG_ID = 1
DEFAULT_ORG_NAME = "Default"
DEFAULT_ORG_SLUG = "default"


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    # Comma separated, lowercase, unique across organizations: SSO sign-ins with a verified
    # email of these domains get an account here (services/identity.py).
    email_domains: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


def ensure_default_org(connection) -> None:
    """Insert the Default organization (id 1) when it is missing; keep PG's id sequence past it."""
    table = Organization.__table__
    if connection.execute(select(table.c.id).where(table.c.id == DEFAULT_ORG_ID)).first() is None:
        connection.execute(insert(table).values(id=DEFAULT_ORG_ID, name=DEFAULT_ORG_NAME, slug=DEFAULT_ORG_SLUG,
                                                description="Organización por defecto"))
    if connection.dialect.name == "postgresql":
        connection.execute(text(
            "SELECT setval(pg_get_serial_sequence('organizations', 'id'), "
            "GREATEST((SELECT MAX(id) FROM organizations), 1))"
        ))


@event.listens_for(Organization.__table__, "after_create")
def _seed_default_org(target, connection, **kw):  # noqa: ARG001
    # create_all (tests, tooling) gets the Default organization too, so org_id=1 is always valid.
    ensure_default_org(connection)


def org_id_column():
    """`org_id` of a tenant-scoped table: NOT NULL, defaults to the Default organization."""
    from sqlalchemy import ForeignKey

    return mapped_column(Integer, ForeignKey("organizations.id"), nullable=False,
                         default=DEFAULT_ORG_ID, server_default=text("1"), index=True)
