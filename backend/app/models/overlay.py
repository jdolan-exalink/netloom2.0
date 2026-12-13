"""Extra WireGuard overlays: one interface (wg1, wg2, ...) per independent VPN network.

The interface described by server_config (wg0) is the implicit default overlay; peers
with overlay_id NULL belong to it. See docs/MULTI-NETWORK.md.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.expression import false as sa_false, true as sa_true

from app.models.organization import org_id_column
from app.database import Base


class Overlay(Base):
    __tablename__ = "overlays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    interface_name: Mapped[str] = mapped_column(String, unique=True, nullable=False)  # wg1, wg2, ...
    subnet: Mapped[str] = mapped_column(String, unique=True, nullable=False)  # 10.60.0.0/24
    address: Mapped[str] = mapped_column(String, nullable=False)  # hub address with prefix: 10.60.0.1/24
    listen_port: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    # Stored like server_config.private_key (the hub's own key, same trust level).
    private_key: Mapped[str] = mapped_column(String, nullable=False)
    public_key: Mapped[str] = mapped_column(String, nullable=False)
    mtu: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1420)
    dns: Mapped[str | None] = mapped_column(String, nullable=True)
    endpoint: Mapped[str | None] = mapped_column(String, nullable=True)  # None: server_config.endpoint
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    # Isolated overlays cannot exchange traffic with the default overlay (other overlays: never).
    isolated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
