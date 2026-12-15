from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.expression import false as sa_false

from app.models.organization import org_id_column
from app.database import Base

if TYPE_CHECKING:
    from app.models.organization import Organization
    from app.models.device import Device
    from app.models.group import UserGroup
    from app.models.network import Network
    from app.models.peer import Peer
    from app.models.refresh_token import RefreshToken


class UserNetworkAccess(Base):
    """Direct assignment of a network to a user with allow/deny action."""
    __tablename__ = "user_network_access"
    __table_args__ = (
        UniqueConstraint("user_id", "network_id", name="uq_user_network_access"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    network_id: Mapped[int] = mapped_column(Integer, ForeignKey("networks.id", ondelete="CASCADE"), nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False, default="allow")  # 'allow' or 'deny'

    user: Mapped["User"] = relationship("User", back_populates="network_access")
    network: Mapped["Network"] = relationship("Network", back_populates="user_access")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    username: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Sees and manages every organization and the global system settings (docs/MULTITENANT.md).
    is_superadmin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # Directory sync switched the account off (AD disabled it or it left the mapped groups); only
    # these are switched back on by the sync, never the ones an admin disabled by hand.
    disabled_by_sync: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_failed_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    auth_source: Mapped[str] = mapped_column(String, nullable=False, default="local")  # 'local' or 'ad'
    # Dashboard role for administrators (is_admin): admin (everything), operator (devices), viewer (read-only).
    role: Mapped[str] = mapped_column(String, nullable=False, default="admin", server_default="admin")
    # TOTP second factor for dashboard sign-in. The secret is encrypted with NETLOOM_SECRET_KEY.
    totp_secret: Mapped[str | None] = mapped_column(String, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    recovery_codes: Mapped[str | None] = mapped_column(String, nullable=True)  # JSON list of sha256 hashes
    oidc_subject: Mapped[str | None] = mapped_column(String, nullable=True)  # "<issuer>|<sub>" once linked
    # SCIM 2.0: the resource id the identity provider addresses (None once SCIM deleted it).
    scim_id: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    scim_external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Client access tokens issued before this instant are refused (revoke_all_user_tokens).
    sessions_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organization: Mapped["Organization"] = relationship("Organization")

    @property
    def org_name(self) -> str | None:
        return self.organization.name if self.organization else None

    # Relationships
    group_memberships: Mapped[list["UserGroup"]] = relationship(
        "UserGroup", back_populates="user", cascade="all, delete-orphan"
    )
    devices: Mapped[list["Device"]] = relationship(
        "Device", back_populates="user", cascade="all, delete-orphan"
    )
    peers: Mapped[list["Peer"]] = relationship(
        "Peer", back_populates="user", foreign_keys="Peer.user_id"
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        "RefreshToken", back_populates="user", cascade="all, delete-orphan"
    )
    network_access: Mapped[list["UserNetworkAccess"]] = relationship(
        "UserNetworkAccess", back_populates="user", cascade="all, delete-orphan"
    )
