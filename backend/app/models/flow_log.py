from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.organization import org_id_column


def _sort_default(context) -> datetime:
    params = context.get_current_parameters()
    return params.get("started_at") or params.get("ended_at") or datetime.now(timezone.utc).replace(tzinfo=None)


class FlowLog(Base):
    """One connection opened by a VPN device, as the hub's conntrack saw it (docs/FLOW-LOGS.md).

    Open flows have no ended_at; flows already running when the collector started have no
    started_at. "out" counts device → destination, "in" the replies.
    """
    __tablename__ = "flow_logs"
    __table_args__ = (Index("ix_flow_logs_org_started", "org_id", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[int] = org_id_column()
    peer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("peers.id", ondelete="SET NULL"), nullable=True, index=True)
    peer_name: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    protocol: Mapped[str] = mapped_column(String, nullable=False)
    src_ip: Mapped[str] = mapped_column(String, nullable=False)
    src_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dst_ip: Mapped[str] = mapped_column(String, nullable=False, index=True)
    dst_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    bytes_out: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    bytes_in: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    packets_out: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    packets_in: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sort_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_sort_default)
    ct_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
