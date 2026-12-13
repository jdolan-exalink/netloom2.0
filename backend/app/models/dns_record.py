from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.organization import org_id_column
from app.database import Base


class DnsRecord(Base):
    """A name the hub's DNS answers inside the VPN domain, besides one per device."""

    __tablename__ = "dns_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()  # tenant (organizations.id), see docs/MULTITENANT.md
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)  # label(s) inside the domain
    address: Mapped[str] = mapped_column(String, nullable=False)  # IPv4 or IPv6
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
