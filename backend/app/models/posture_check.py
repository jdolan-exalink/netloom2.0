"""Posture checks per rule (docs/CLIENT_API.md, "Device posture").

A named, reusable set of posture requirements (same meaning as the global ones in
``server_config.posture_*``) that allow rules may require: a ``Policy`` or a
``GroupNetworkAccess`` cell with checks only applies to devices that pass all of them.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.expression import false as sa_false

from app.database import Base
from app.models.organization import org_id_column

policy_posture_checks = Table(
    "policy_posture_checks",
    Base.metadata,
    Column("policy_id", Integer, ForeignKey("policies.id", ondelete="CASCADE"), primary_key=True),
    Column("posture_check_id", Integer, ForeignKey("posture_checks.id", ondelete="CASCADE"), primary_key=True,
           index=True),
)

group_network_access_posture_checks = Table(
    "group_network_access_posture_checks",
    Base.metadata,
    Column("access_id", Integer, ForeignKey("group_network_access.id", ondelete="CASCADE"), primary_key=True),
    Column("posture_check_id", Integer, ForeignKey("posture_checks.id", ondelete="CASCADE"), primary_key=True,
           index=True),
)


class PostureCheck(Base):
    __tablename__ = "posture_checks"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_posture_checks_org_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    min_os: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON {"windows": "10.0.19045"}
    disk_encryption: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    antivirus: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    firewall: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    managed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # Location: {"action": "allow"|"deny", "countries": ["AR", ...]} (country of the public IP).
    location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Network ranges: {"public": {"action", "cidrs"} | null, "local": {"action", "cidrs"} | null}.
    network: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Running processes per platform: {"windows": ["C:\\...\\agent.exe"], "macos": [...], "linux": [...]}.
    processes: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())

    # The attribute names posture_service.evaluate reads on ServerConfig: one set of rules.
    @property
    def posture_min_os(self) -> str | None:
        return self.min_os

    @property
    def posture_disk_encryption(self) -> bool:
        return self.disk_encryption

    @property
    def posture_antivirus(self) -> bool:
        return self.antivirus

    @property
    def posture_firewall(self) -> bool:
        return self.firewall

    @property
    def posture_managed(self) -> bool:
        return self.managed

    @property
    def posture_location(self) -> dict | None:
        return self.location

    @property
    def posture_network(self) -> dict | None:
        return self.network

    @property
    def posture_processes(self) -> dict | None:
        return self.processes
