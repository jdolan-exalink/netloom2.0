from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql.expression import false as sa_false

from app.models.organization import org_id_column
from app.database import Base
from sqlalchemy import event

def _utcnow() -> datetime:
    from datetime import timezone
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the DateTime columns


if TYPE_CHECKING:
    from app.models.user import User
    from app.models.device import Device
    from app.models.overlay import Overlay


class Peer(Base):
    __tablename__ = "peers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, nullable=False)
    peer_type: Mapped[str] = mapped_column(String, nullable=False)  # 'roadwarrior', 'managed', or 'branch_office'
    device_type: Mapped[str | None] = mapped_column(String, nullable=True)  # laptop, ios, android, router, server
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
                                                active_history=True)  # old owner: client_events
    device_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("devices.id", ondelete="SET NULL"), nullable=True)
    private_key: Mapped[str] = mapped_column(String, nullable=False)  # "" when the device keeps it (key_source="client")
    # "server": NetLoom generated the pair; "client": the device generated it and only sent its public key.
    key_source: Mapped[str] = mapped_column(String, nullable=False, default="server", server_default="server")
    key_rotated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Device approval (server_config.device_approval_required): "approved" | "pending". A new
    # device waiting for approval is also disabled; a new key waits in pending_public_key.
    approval_status: Mapped[str] = mapped_column(String, nullable=False, default="approved", server_default="approved")
    # Device posture: the device's last self-report and what the hub made of it (posture_service).
    posture_report: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    posture_reported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    posture_status: Mapped[str | None] = mapped_column(String, nullable=True)  # ok | failing | unknown
    posture_failures: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    posture_exempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # Session expiry (session_expiry_service): the last interactive sign-in from this device (a new
    # device starts at creation; NULL: an admin asked for a new sign-in), whether it is expired (the
    # state permissions were applied with) and whether the device is left out.
    session_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=lambda: _utcnow())
    session_expired: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    session_expiry_exempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # Per-rule posture checks: {"<check id>": {"status": ok|failing|unknown, "failures": [...]}}.
    posture_check_results: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    # The public source IP the hub sees (location / network posture checks): the WireGuard endpoint
    # ("wireguard") or the IP of the last heartbeat ("api"); private and CGNAT addresses are never kept.
    public_ip: Mapped[str | None] = mapped_column(String, nullable=True)
    public_ip_source: Mapped[str | None] = mapped_column(String, nullable=True)
    public_ip_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pending_public_key: Mapped[str | None] = mapped_column(String, nullable=True)
    public_key: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    preshared_key: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_ip: Mapped[str] = mapped_column(String, unique=True, nullable=False)  # e.g., 100.169.0.2/32
    network_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("networks.id"), nullable=True)
    # Extra WireGuard overlay (wg1, wg2, ...). NULL: the default overlay served by server_config (wg0).
    overlay_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("overlays.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    tunnel_mode: Mapped[str] = mapped_column(String, nullable=False, default="split")  # 'full' or 'split'
    remote_subnets: Mapped[str | None] = mapped_column(String, nullable=True)  # JSON array, branch_office only
    dns: Mapped[str | None] = mapped_column(String, nullable=True)
    persistent_keepalive: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    config_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)  # System peer (VPN server) - cannot be deleted
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set when the device was switched off because its owner's account was disabled,
    # so re-enabling the account brings back only those devices.
    disabled_with_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    created_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    last_config_hash: Mapped[str | None] = mapped_column(String, nullable=True)  # Hash of last downloaded config
    desired_config_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    applied_config_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_config_applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Mesh (P2P) candidates reported by the device's agent.
    mesh_listen_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mesh_local_endpoints: Mapped[str | None] = mapped_column(String, nullable=True)  # JSON list of "ip:port"
    mesh_reported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The agent filters inbound tunnel traffic itself (nftables), so port-limited pairs may link directly.
    mesh_nat: Mapped[str] = mapped_column(String, nullable=False, default="unknown", server_default="unknown")
    mesh_firewall: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    last_config_downloaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # When config was last downloaded
    os: Mapped[str | None] = mapped_column(String, nullable=True)  # Detected client OS: windows, macos, linux, android, ios
    client_version: Mapped[str | None] = mapped_column(String, nullable=True)  # From the client's User-Agent (NETLoom/x.y.z)
    # The app declared it applies WireGuard preshared keys (docs/POST-QUANTUM.md): only then it gets one.
    psk_capable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    description: Mapped[str | None] = mapped_column(String, nullable=True)  # User notes/description

    user: Mapped["User | None"] = relationship("User", back_populates="peers", foreign_keys=[user_id])
    device: Mapped["Device | None"] = relationship("Device")
    network: Mapped["Network"] = relationship("Network", foreign_keys=[network_id])
    overlay: Mapped["Overlay | None"] = relationship("Overlay")
    networks_owned: Mapped[list["Network"]] = relationship("Network", back_populates="peer", foreign_keys="Network.peer_id")
    network_access: Mapped[list["PeerNetworkAccess"]] = relationship("PeerNetworkAccess", cascade="all, delete-orphan", back_populates="peer")
    group_memberships: Mapped[list["PeerGroupMember"]] = relationship(
        "PeerGroupMember", cascade="all, delete-orphan", back_populates="peer"
    )


class PeerNetworkAccess(Base):
    __tablename__ = "peer_network_access"
    __table_args__ = (
        UniqueConstraint("peer_id", "network_id", name="uq_peer_network_access"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    peer_id: Mapped[int] = mapped_column(Integer, ForeignKey("peers.id", ondelete="CASCADE"), nullable=False)
    network_id: Mapped[int] = mapped_column(Integer, ForeignKey("networks.id", ondelete="CASCADE"), nullable=False)

    peer: Mapped["Peer"] = relationship("Peer", back_populates="network_access")
    network: Mapped["Network"] = relationship("Network", back_populates="peer_access")


class PeerOverride(Base):
    __tablename__ = "peer_overrides"
    __table_args__ = (
        UniqueConstraint("peer_id", "network_id", name="uq_peer_network_override"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    peer_id: Mapped[int] = mapped_column(Integer, ForeignKey("peers.id", ondelete="CASCADE"), nullable=False)
    network_id: Mapped[int] = mapped_column(Integer, ForeignKey("networks.id", ondelete="CASCADE"), nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)  # 'allow' or 'deny'
    reason: Mapped[str | None] = mapped_column(String, nullable=True)

    peer: Mapped["Peer"] = relationship("Peer")
    network: Mapped["Network"] = relationship("Network")


@event.listens_for(Peer.public_key, "set", active_history=True)
def _new_key_drops_psk(target, value, oldvalue, initiator):  # noqa: ARG001
    """rotate-key, regenerate-keys or an approved new key: the old PSK (known to the old
    computer) must not stay with the new one. The next "psk" heartbeat issues a fresh one."""
    from sqlalchemy.orm.base import NO_VALUE, NEVER_SET
    if oldvalue in (NO_VALUE, NEVER_SET, None) or oldvalue == value:
        return
    target.preshared_key = None
    target.psk_capable = False
