from datetime import datetime

from pydantic import BaseModel


class MetricBucket(BaseModel):
    ts: datetime  # bucket start, UTC
    rx: int  # bytes the hub received from the device (its upload)
    tx: int  # bytes the hub sent to the device (its download)
    connected_ratio: float | None  # share of the bucket with a recent handshake; None = no data


class MetricTotals(BaseModel):
    rx: int
    tx: int
    connected_ratio: float | None


class PeerMetricsResponse(BaseModel):
    range: str
    tz: str = "UTC"  # time zone the 6 h and day buckets are aligned to
    bucket_seconds: int
    sample_interval: int
    buckets: list[MetricBucket]
    totals: MetricTotals
    last_handshake: int = 0  # live, epoch seconds, 0 = never / not in WireGuard
    last_connected_at: datetime | None = None  # last stored connected sample
