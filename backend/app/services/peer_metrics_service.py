"""Per-device metrics: traffic and connection history from the hub's WireGuard counters.

A leader-only loop (`watch_peer_metrics` in app.main) calls Sampler.tick every
NETLOOM_PEER_METRICS_INTERVAL seconds: one row per device with something to report
(connected or with traffic), the hourly rollup of the current hour, and once an hour the
retention cleanup (raw 48 h, hourly 30 days). See
docs/superpowers/specs/2026-12-16-metricas-por-equipo-design.md.

Counters: the previous reading of each device lives in memory. First reading, a new public
key or any negative delta (WireGuard restarted) count 0 and start over.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.peer import Peer
from app.models.peer_metric import PeerMetricHourly, PeerMetricSample

logger = logging.getLogger(__name__)

RAW_RETENTION = timedelta(hours=48)
HOURLY_RETENTION = timedelta(days=30)
PURGE_EVERY = timedelta(hours=1)
HOUR = timedelta(hours=1)

# range → (span seconds, bucket seconds, source)
RANGES: dict[str, tuple[int, int, str]] = {
    "1h": (3600, 60, "raw"),
    "24h": (86400, 1800, "raw"),
    "7d": (7 * 86400, 6 * 3600, "hourly"),
    "30d": (30 * 86400, 86400, "hourly"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _epoch(dt: datetime) -> int:
    return int(dt.replace(tzinfo=timezone.utc).timestamp())


def _from_epoch(sec: int) -> datetime:
    return datetime.fromtimestamp(sec, timezone.utc).replace(tzinfo=None)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def interval() -> int:
    return max(10, int(settings.peer_metrics_interval))


# ── Sampling ─────────────────────────────────────────────────────────────────

class Sampler:
    """Turns successive `wg show` readings into per-device deltas. One per process."""

    def __init__(self) -> None:
        self._last: dict[int, tuple[str, int, int]] = {}  # peer_id → (public_key, rx, tx)
        self._purged_at: datetime | None = None

    def reset(self) -> None:
        """Forget every baseline (leadership lost: another hub has other counters)."""
        self._last.clear()

    def sample(self, db: Session, statuses: dict, now: datetime) -> int:
        """Write one batch of samples; returns how many rows were written."""
        rows = []
        seen: set[int] = set()
        devices = db.query(Peer.id, Peer.public_key).filter(
            Peer.peer_type != "server", Peer.is_system == False  # noqa: E712
        ).all()
        for peer_id, key in devices:
            st = statuses.get(key) if key else None
            if st is None:
                continue
            seen.add(peer_id)
            prev = self._last.get(peer_id)
            self._last[peer_id] = (key, st.rx_bytes, st.tx_bytes)
            rx = tx = 0
            if prev is not None and prev[0] == key:
                rx, tx = st.rx_bytes - prev[1], st.tx_bytes - prev[2]
                if rx < 0 or tx < 0:  # counters went back: WireGuard (or the container) restarted
                    rx = tx = 0
            if st.is_online or rx or tx:
                rows.append({"peer_id": peer_id, "ts": now, "rx_bytes": rx, "tx_bytes": tx,
                             "connected": bool(st.is_online)})
        for gone in set(self._last) - seen:  # removed from WireGuard: a new baseline when it comes back
            del self._last[gone]
        if rows:
            db.execute(insert(PeerMetricSample), rows)
        db.commit()
        return len(rows)

    def tick(self, db: Session, statuses: dict, now: datetime | None = None) -> None:
        now = now or _now()
        self.sample(db, statuses, now)
        rollup(db, now)
        if self._purged_at is None or now - self._purged_at >= PURGE_EVERY:
            purge(db, now)
            self._purged_at = now


def rollup(db: Session, now: datetime) -> None:
    """(Re)compute the hourly rows from the last rolled-up hour (maybe incomplete) to the current one."""
    current = _hour(now)
    oldest = _hour(now - RAW_RETENTION)
    last = db.query(func.max(PeerMetricHourly.hour)).scalar()
    if last is None:
        first = db.query(func.min(PeerMetricSample.ts)).filter(PeerMetricSample.ts >= oldest).scalar()
        if first is None:
            return
        start = _hour(first)
    else:
        start = max(last, oldest)
    connected = func.sum(case((PeerMetricSample.connected == True, 1), else_=0))  # noqa: E712
    hour = start
    while hour <= current:
        end = hour + HOUR
        grouped = db.query(
            PeerMetricSample.peer_id, func.sum(PeerMetricSample.rx_bytes), func.sum(PeerMetricSample.tx_bytes),
            connected, func.count(PeerMetricSample.id),
        ).filter(PeerMetricSample.ts >= hour, PeerMetricSample.ts < end).group_by(PeerMetricSample.peer_id).all()
        db.query(PeerMetricHourly).filter(PeerMetricHourly.hour == hour).delete(synchronize_session=False)
        if grouped:
            db.execute(insert(PeerMetricHourly), [
                {"peer_id": pid, "hour": hour, "rx_bytes": int(rx or 0), "tx_bytes": int(tx or 0),
                 "connected_samples": int(conn or 0), "samples": int(n)}
                for pid, rx, tx, conn, n in grouped
            ])
        hour = end
    db.commit()


def purge(db: Session, now: datetime) -> None:
    db.query(PeerMetricSample).filter(PeerMetricSample.ts < now - RAW_RETENTION).delete(synchronize_session=False)
    db.query(PeerMetricHourly).filter(PeerMetricHourly.hour < now - HOURLY_RETENTION).delete(synchronize_session=False)
    db.commit()


SAMPLER = Sampler()


def run_tick(session_factory) -> None:
    """One loop iteration on the leader (never raises)."""
    from app.services import wg_service

    try:
        statuses = wg_service.get_peer_statuses()
    except Exception:  # noqa: BLE001
        logger.exception("Peer metrics: could not read WireGuard")
        return
    with session_factory() as db:
        try:
            SAMPLER.tick(db, statuses)
        except Exception:  # noqa: BLE001
            db.rollback()
            logger.exception("Peer metrics: sampling failed")


# ── Queries ──────────────────────────────────────────────────────────────────

def series(db: Session, peer: Peer, range_key: str, now: datetime | None = None) -> dict:
    """Buckets (ts, rx, tx, connected_ratio) and totals for one device over a range."""
    now = now or _now()
    span, size, source = RANGES[range_key]
    step = interval()
    now_s = _epoch(now)
    end_s = (now_s // size + 1) * size
    start_s = end_s - span
    n = span // size
    rx = [0] * n
    tx = [0] * n
    conn = [0] * n

    if source == "raw":
        col = PeerMetricSample.ts
        rows = db.query(col, PeerMetricSample.rx_bytes, PeerMetricSample.tx_bytes, PeerMetricSample.connected).filter(
            PeerMetricSample.peer_id == peer.id, col >= _from_epoch(start_s), col < _from_epoch(end_s)).all()
        data = ((ts, r, t, 1 if c else 0) for ts, r, t, c in rows)
    else:
        col = PeerMetricHourly.hour
        rows = db.query(col, PeerMetricHourly.rx_bytes, PeerMetricHourly.tx_bytes,
                        PeerMetricHourly.connected_samples).filter(
            PeerMetricHourly.peer_id == peer.id, col >= _from_epoch(start_s), col < _from_epoch(end_s)).all()
        data = iter(rows)
    for ts, r, t, c in data:
        i = (_epoch(ts) - start_s) // size
        if 0 <= i < n:
            rx[i] += int(r or 0)
            tx[i] += int(t or 0)
            conn[i] += int(c or 0)

    # Before the first stored data (on this server) or the device's creation there is nothing to say.
    first = db.query(func.min(col)).scalar()
    since_s = None
    if first is not None:
        since_s = _epoch(first)
        if peer.created_at is not None:
            since_s = max(since_s, _epoch(peer.created_at))

    buckets = []
    covered_total = 0
    conn_total = 0
    for i in range(n):
        b_start = start_s + i * size
        covered = 0
        if since_s is not None:
            covered = min(b_start + size, now_s) - max(b_start, since_s)
        ratio = None
        if covered > 0:
            ratio = min(1.0, conn[i] * step / covered)
            covered_total += covered
            conn_total += conn[i]
        buckets.append({"ts": datetime.fromtimestamp(b_start, timezone.utc), "rx": rx[i], "tx": tx[i],
                        "connected_ratio": None if ratio is None else round(ratio, 4)})

    return {
        "range": range_key,
        "bucket_seconds": size,
        "sample_interval": step,
        "buckets": buckets,
        "totals": {
            "rx": sum(rx),
            "tx": sum(tx),
            "connected_ratio": round(min(1.0, conn_total * step / covered_total), 4) if covered_total else None,
        },
        "last_connected_at": _aware(last_connected_at(db, peer.id)),
    }


def last_connected_at(db: Session, peer_id: int) -> datetime | None:
    ts = db.query(func.max(PeerMetricSample.ts)).filter(
        PeerMetricSample.peer_id == peer_id, PeerMetricSample.connected == True  # noqa: E712
    ).scalar()
    if ts is not None:
        return ts
    return db.query(func.max(PeerMetricHourly.hour)).filter(
        PeerMetricHourly.peer_id == peer_id, PeerMetricHourly.connected_samples > 0
    ).scalar()


def totals_24h(db: Session, now: datetime | None = None) -> dict[int, tuple[int, int]]:
    """peer_id → (rx, tx) over the last 24 hourly rows (the current hour included): one grouped query."""
    since = _hour(now or _now()) - timedelta(hours=23)
    rows = db.query(PeerMetricHourly.peer_id, func.sum(PeerMetricHourly.rx_bytes),
                    func.sum(PeerMetricHourly.tx_bytes)).filter(
        PeerMetricHourly.hour >= since).group_by(PeerMetricHourly.peer_id).all()
    return {pid: (int(r or 0), int(t or 0)) for pid, r, t in rows}
