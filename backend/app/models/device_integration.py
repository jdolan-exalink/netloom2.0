"""MDM/EDR integrations (docs/MDM-EDR.md): who else vouches for a device."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.expression import false as sa_false
from sqlalchemy.sql.expression import true as sa_true

from app.database import Base


class DeviceIntegration(Base):
    """One MDM/EDR: pulled every 15 minutes (intune, crowdstrike, sentinelone) or pushed to
    (webhook). Global, like the rest of posture."""
    __tablename__ = "device_integrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    config: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")  # JSON, not secret
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)  # secret_box.MDM
    token_hash: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)  # webhook: sha256 of its token
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    device_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class DeviceComplianceRecord(Base):
    """What an integration says about one of its devices. Pull integrations replace their rows on
    every successful sync; webhook rows are upserted and ignored after 7 days."""
    __tablename__ = "device_compliance"
    __table_args__ = (
        UniqueConstraint("integration_id", "external_id", name="uq_device_compliance_ext"),
        Index("ix_device_compliance_serial", "serial_norm"),
        Index("ix_device_compliance_host", "host_norm"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    integration_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("device_integrations.id", ondelete="CASCADE"), nullable=False, index=True)
    external_id: Mapped[str] = mapped_column(String, nullable=False)
    hostname: Mapped[str | None] = mapped_column(String, nullable=True)
    host_norm: Mapped[str | None] = mapped_column(String, nullable=True)
    serial: Mapped[str | None] = mapped_column(String, nullable=True)
    serial_norm: Mapped[str | None] = mapped_column(String, nullable=True)
    compliant: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    detail: Mapped[str | None] = mapped_column(String, nullable=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # when NetLoom got it
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when the tool last heard from it
