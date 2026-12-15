from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.organization import org_id_column
from app.database import Base


class EnrollmentKey(Base):
    """A secret an admin hands to unattended machines so they can join without a person's login.

    Only a SHA-256 of the key is stored; the key itself is shown once, at creation.
    Each use creates a machine identity (users.auth_source = "machine") that owns one peer.
    """

    __tablename__ = "enrollment_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, nullable=False)
    key_hash: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    key_prefix: Mapped[str] = mapped_column(String, nullable=False)  # first chars, to recognise it in the list
    reusable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = unlimited (reusable keys only)
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    group_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON list of peer_groups.id
    tunnel_mode: Mapped[str] = mapped_column(String, nullable=False, default="split")
    device_type: Mapped[str] = mapped_column(String, nullable=False, default="server")
    # VPN network the machines join (None: the default network, wg0). Same organization, enabled.
    preapproved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")  # skips device approval
    overlay_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("overlays.id", ondelete="SET NULL"),
                                                   nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
