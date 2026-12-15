from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.organization import org_id_column
from app.database import Base


class Network(Base):
    __tablename__ = "networks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    subnet: Mapped[str] = mapped_column(String, unique=True, nullable=False)  # CIDR
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    network_type: Mapped[str] = mapped_column(String, nullable=False, default="lan")  # 'lan' or 'vpn'
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Reachable by devices in posture quarantine (update or antivirus servers to fix themselves).
    remediation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    nat_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    gateway_ip: Mapped[str | None] = mapped_column(String, nullable=True)
    # The ACTIVE gateway site: the primary, or the backup while failed over (route failover).
    peer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("peers.id", ondelete="SET NULL"), nullable=True)
    # Route failover (docs/superpowers/specs/2026-12-15-failover-design.md): a backup site that
    # takes the network when the primary has no tunnel; failover_from_peer_id is the primary while
    # the backup is in use (NULL = on the primary).
    backup_peer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("peers.id", ondelete="SET NULL"), nullable=True)
    failover_from_peer_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("peers.id", ondelete="SET NULL"), nullable=True)
    failover_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    primary_up_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # for the 5-minute failback
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    peer: Mapped["Peer"] = relationship("Peer", foreign_keys=[peer_id], back_populates="networks_owned")
    peer_access: Mapped[list["PeerNetworkAccess"]] = relationship("PeerNetworkAccess", back_populates="network")
    group_access: Mapped[list["GroupNetworkAccess"]] = relationship("GroupNetworkAccess", back_populates="network")
    user_access: Mapped[list["UserNetworkAccess"]] = relationship("UserNetworkAccess", back_populates="network")
    ip_groups: Mapped[list["IpGroup"]] = relationship("IpGroup", back_populates="network", cascade="all, delete-orphan")
