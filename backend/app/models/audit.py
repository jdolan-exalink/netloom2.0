from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.organization import org_id_column
from app.database import Base


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    actor_device_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("devices.id"), nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)  # e.g., peer.create, policy.update
    target_type: Mapped[str | None] = mapped_column(String, nullable=True)  # peer, network, zone, group, user
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    details: Mapped[str | None] = mapped_column(String, nullable=True)  # JSON
    ip_address: Mapped[str | None] = mapped_column(String, nullable=True)
    # JSON {"field": {"old": ..., "new": ...}} for updates, so the log can show a before/after diff.
    changes: Mapped[str | None] = mapped_column(Text, nullable=True)
