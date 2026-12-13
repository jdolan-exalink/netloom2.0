"""A branch router (MikroTik or OPNsense) that NetLoom manages over SSH."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.organization import org_id_column
from app.database import Base

if TYPE_CHECKING:
    from app.models.peer import Peer


class RouterTarget(Base):
    __tablename__ = "router_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    peer_id: Mapped[int] = mapped_column(Integer, ForeignKey("peers.id", ondelete="CASCADE"), unique=True, nullable=False)
    vendor: Mapped[str] = mapped_column(String, nullable=False)  # 'mikrotik' | 'opnsense'
    host: Mapped[str] = mapped_column(String, nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=22)
    username: Mapped[str] = mapped_column(String, nullable=False)
    auth_method: Mapped[str] = mapped_column(String, nullable=False, default="password")  # 'password' | 'key'
    secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet(password or private key)
    interface_name: Mapped[str] = mapped_column(String, nullable=False, default="netloom")
    host_key_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)  # SHA256:..., pinned on first use
    auto_sync: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_status: Mapped[str] = mapped_column(String, nullable=False, default="never")
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    peer: Mapped["Peer"] = relationship("Peer")
