from datetime import datetime

from sqlalchemy import true, Boolean, DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.organization import org_id_column


class DnsForward(Base):
    """Split DNS: questions for `domain` (and below) go to `servers` instead of the upstreams,
    for the devices of `group_ids` (empty = the whole organization).
    docs/superpowers/specs/2026-12-15-split-dns-design.md"""

    __tablename__ = "dns_forwards"
    __table_args__ = (UniqueConstraint("org_id", "domain", name="uq_dns_forward_domain"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()
    domain: Mapped[str] = mapped_column(String, nullable=False)  # lowercase, no trailing dot
    servers: Mapped[str] = mapped_column(String, nullable=False)  # "10.10.10.53,10.10.10.54"
    group_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")  # JSON list
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
