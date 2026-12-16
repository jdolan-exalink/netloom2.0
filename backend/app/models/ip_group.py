from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, false, func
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
    domains: Mapped[list["IpGroupDomain"]] = relationship(
        "IpGroupDomain", back_populates="ip_group", cascade="all, delete-orphan",
        order_by="IpGroupDomain.name",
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


class IpGroupDomain(Base):
    """A destination of a resource given by name (docs/DESTINOS-DOMINIO.md).

    An exact name (`intranet.empresa.com`) is resolved by the leader's background job
    (domain_service); the compiler only ever reads `resolved_ips`. A wildcard (`*.empresa.local`)
    cannot be resolved in advance: it only routes DNS to the hub.
    """
    __tablename__ = "ip_group_domains"
    __table_args__ = (
        UniqueConstraint("ip_group_id", "name", "protocol", "port_start", "port_end", name="uq_ip_group_domain"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ip_group_id: Mapped[int] = mapped_column(Integer, ForeignKey("ip_groups.id", ondelete="CASCADE"), nullable=False,
                                             index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)  # ASCII (IDNA), lowercase, maybe "*." first
    protocol: Mapped[str | None] = mapped_column(String, nullable=True)
    port_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    port_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    # Last good answer (JSON list, IPv4 first, at most 32) and when it was obtained.
    resolved_ips: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the job resolves it again (NULL = as soon as possible).
    next_resolve_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    # Private answers (RFC1918, 100.64/10, ULA) count only when a split DNS rule of the organization
    # resolved the name, or when the admin trusts the public DNS for this domain.
    trust_public_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # IPv4 seen recently (JSON {ip: ISO time}): round-robin/CDN answers are kept for a grace window.
    seen_ips: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    # Addresses of the last answer that were not applied, and why (JSON [{ip, reason}]).
    dropped_ips: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    ip_group: Mapped["IpGroup"] = relationship("IpGroup", back_populates="domains")

    @property
    def seen(self) -> dict[str, str]:
        try:
            value = json.loads(self.seen_ips or "{}")
        except (TypeError, ValueError):
            return {}
        return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}

    @property
    def dropped(self) -> list[dict]:
        try:
            value = json.loads(self.dropped_ips or "[]")
        except (TypeError, ValueError):
            return []
        return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []

    @property
    def wildcard(self) -> bool:
        return self.name.startswith("*.")

    @property
    def ips(self) -> list[str]:
        try:
            value = json.loads(self.resolved_ips or "[]")
        except (TypeError, ValueError):
            return []
        return [str(v) for v in value] if isinstance(value, list) else []

    @property
    def ipv4(self) -> list[str]:
        """The addresses the hub applies: its firewall is IPv4 only."""
        return [ip for ip in self.ips if ":" not in ip]

    @property
    def port_label(self) -> str | None:
        if self.port_start is None or self.port_end is None:
            return None
        protocol = self.protocol or "tcp"
        if self.port_start == self.port_end:
            return f"{protocol}/{self.port_start}"
        return f"{protocol}/{self.port_start}-{self.port_end}"
