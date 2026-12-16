"""Event export to SIEMs (docs/SIEM.md): destinations and the outbox the leader drains."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.expression import false as sa_false
from sqlalchemy.sql.expression import true as sa_true

from app.database import Base


class EventExportDestination(Base):
    """A webhook or syslog server that receives audit (and optionally connection) events. Global."""
    __tablename__ = "event_export_destinations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # webhook | syslog
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=sa_true())
    config: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")  # JSON, not secret
    header_value: Mapped[str | None] = mapped_column(Text, nullable=True)  # secret_box.SIEM
    hmac_secret: Mapped[str | None] = mapped_column(Text, nullable=True)  # secret_box.SIEM
    org_ids: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list; null: every organization
    action_prefixes: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list; null: every action
    connection_events: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    dropped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class EventExportOutbox(Base):
    """One event waiting for (or done with) one destination."""
    __tablename__ = "event_export_outbox"
    __table_args__ = (
        Index("ix_event_export_outbox_due", "destination_id", "status", "next_attempt_at"),
        Index("ix_event_export_outbox_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("event_export_destinations.id", ondelete="CASCADE"), nullable=False)
    event: Mapped[str] = mapped_column(Text, nullable=False)  # JSON, the v1 event
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
