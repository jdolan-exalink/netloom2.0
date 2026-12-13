from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.organization import org_id_column
from app.database import Base


class IpGroup(Base):
    """A named group of specific IPs within a network (e.g. 'Servidores', 'Impresoras')."""
    __tablename__ = "ip_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    network_id: Mapped[int] = mapped_column(Integer, ForeignKey("networks.id", ondelete="CASCADE"), nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    network = relationship("Network", back_populates="ip_groups")
    entries: Mapped[list["IpGroupEntry"]] = relationship(
        "IpGroupEntry", back_populates="ip_group", cascade="all, delete-orphan",
        order_by="IpGroupEntry.ip_address",
    )
    dest_policies: Mapped[list["Policy"]] = relationship(
        "Policy", back_populates="dest_ip_group", cascade="all, delete-orphan",
    )


class IpGroupEntry(Base):
    """A destination (host or CIDR) with an optional port range inside an IpGroup."""
    __tablename__ = "ip_group_entries"
    __table_args__ = (
        UniqueConstraint(
            "ip_group_id",
            "ip_address",
            "protocol",
            "port_start",
            "port_end",
            name="uq_ip_group_entry",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ip_group_id: Mapped[int] = mapped_column(Integer, ForeignKey("ip_groups.id", ondelete="CASCADE"), nullable=False)
    # A host (192.168.70.4) or a CIDR (192.168.70.0/28).
    ip_address: Mapped[str] = mapped_column(String, nullable=False)
    # 'tcp', 'udp' or 'both'; only meaningful when a port is set.
    protocol: Mapped[str | None] = mapped_column(String, nullable=True)
    port_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    port_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    ip_group: Mapped["IpGroup"] = relationship("IpGroup", back_populates="entries")

    @property
    def is_full_ip(self) -> bool:
        """No port restriction: the whole destination is open on every port."""
        return self.port_start is None and self.port_end is None

    @property
    def port_label(self) -> str | None:
        """Human readable port description, e.g. 'tcp/5432' or 'tcp/8000-8100'."""
        if self.port_start is None or self.port_end is None:
            return None
        protocol = self.protocol or "tcp"
        if self.port_start == self.port_end:
            return f"{protocol}/{self.port_start}"
        return f"{protocol}/{self.port_start}-{self.port_end}"
