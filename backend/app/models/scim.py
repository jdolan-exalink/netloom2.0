"""SCIM 2.0 provisioning: tokens per organization and the groups the identity provider pushes
(docs/superpowers/specs/2026-12-15-scim-design.md)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.organization import org_id_column


class ScimToken(Base):
    """Bearer token of one identity provider; what it pushes lands in its organization.
    Only a SHA-256 is stored; the token is shown once."""

    __tablename__ = "scim_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()
    name: Mapped[str] = mapped_column(String, nullable=False)
    prefix: Mapped[str] = mapped_column(String, nullable=False)
    token_hash: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ScimGroup(Base):
    """A group of the identity provider, linked (or not yet) to a NetLoom group."""

    __tablename__ = "scim_groups"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # uuid4, the SCIM id
    org_id: Mapped[int] = org_id_column()
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    peer_group_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("peer_groups.id", ondelete="SET NULL", name="fk_scim_groups_peer_group"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ScimGroupMember(Base):
    __tablename__ = "scim_group_members"
    __table_args__ = (UniqueConstraint("scim_group_id", "user_id", name="uq_scim_group_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scim_group_id: Mapped[str] = mapped_column(String, ForeignKey("scim_groups.id", ondelete="CASCADE"),
                                               nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
                                         index=True)
