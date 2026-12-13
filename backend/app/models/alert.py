from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.organization import org_id_column
from app.database import Base


class Alert(Base):
    """An in-app alert opened by the evaluator and resolved when its condition goes away.

    `key` identifies the condition (e.g. "site_offline:12"): at most one open alert per key.
    """

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    key: Mapped[str] = mapped_column(String, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # site_offline, config_drift, tls_expiring, ...
    severity: Mapped[str] = mapped_column(String, nullable=False, default="warning")  # info, warning, critical
    subject: Mapped[str | None] = mapped_column(String, nullable=True)  # peer name, cert path, ...
    subject_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # peer id when it is about a peer
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
