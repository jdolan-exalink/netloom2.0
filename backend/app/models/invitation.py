from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.organization import org_id_column


class Invitation(Base):
    """An email invitation to join an organization (docs/INVITACIONES.md).

    Only a SHA-256 of the token is stored; the link is shown once, when it is created or resent.
    Status is derived: accepted_at, revoked_at, expires_at (else pending).
    """

    __tablename__ = "invitations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    email: Mapped[str] = mapped_column(String, nullable=False, index=True)  # lowercase
    # admin / operator / viewer (dashboard) or user (VPN only).
    role: Mapped[str] = mapped_column(String, nullable=False, default="user")
    group_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON list of peer_groups.id
    language: Mapped[str] = mapped_column(String, nullable=False, default="es")  # of the email
    token_hash: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    accepted_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Last email attempt: when it went out, or why it did not (SMTP never blocks the invitation).
    email_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    email_error: Mapped[str | None] = mapped_column(String, nullable=True)
