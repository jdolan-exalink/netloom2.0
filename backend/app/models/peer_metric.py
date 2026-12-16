from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PeerMetricSample(Base):
    """One sample of a device's traffic, as the hub's WireGuard counters saw it (kept 48 h).

    rx = bytes the hub received from the device, tx = bytes it sent to it, since the previous
    sample. Only samples with something in them are stored (connected or with traffic): no row
    means the device was offline. Organization scope comes from the device.
    """
    __tablename__ = "peer_metric_samples"
    __table_args__ = (
        Index("ix_peer_metric_samples_peer_ts", "peer_id", "ts"),
        Index("ix_peer_metric_samples_ts", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    peer_id: Mapped[int] = mapped_column(Integer, ForeignKey("peers.id", ondelete="CASCADE"), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime, nullable=False)  # UTC
    rx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class PeerMetricHourly(Base):
    """Hourly rollup of peer_metric_samples (kept 30 days); the current hour is kept up to date."""
    __tablename__ = "peer_metric_hourly"
    __table_args__ = (Index("ix_peer_metric_hourly_hour", "hour"),)

    peer_id: Mapped[int] = mapped_column(Integer, ForeignKey("peers.id", ondelete="CASCADE"), primary_key=True)
    hour: Mapped[datetime] = mapped_column(DateTime, primary_key=True)  # UTC, start of the hour
    rx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    tx_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    connected_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    samples: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
