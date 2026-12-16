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
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import case, func, insert
from sqlalchemy.exc import IntegrityError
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


def seconds_to_next_tick(now: float, every: int) -> float:
    """Sleep until the next wall-clock multiple of the interval (samples line up with the buckets)."""
    left = every - (now % every)
    return left if left > 0 else every


# ── Sampling ─────────────────────────────────────────────────────────────────

class Sampler:
    """Turns successive `wg show` readings into per-device deltas. One per process."""

    def __init__(self) -> None:
        self._last: dict[int, tuple[str, int, int]] = {}  # peer_id → (public_key, rx, tx)
        self._purged_at: datetime | None = None
        self._rolled: datetime | None = None  # hour of the last rollup by this process
        self._warned_empty = False

    def reset(self) -> None:
        """Forget every baseline (leadership lost: another hub has other counters)."""
        self._last.clear()
        self._rolled = None

    def _devices(self, db: Session) -> list[tuple[int, str]]:
        return db.query(Peer.id, Peer.public_key).filter(
            Peer.peer_type != "server", Peer.is_system == False  # noqa: E712
        ).all()

    def sample(self, db: Session, statuses: dict, now: datetime) -> int:
        """Write one batch of samples; returns how many rows were written.

        The new baselines are kept only once the batch is committed: a failed round leaves the
        previous ones, so the next round still counts everything since then.
        """
        rows = []
        baselines: dict[int, tuple[str, int, int]] = {}
        for peer_id, key in self._devices(db):
            st = statuses.get(key) if key else None
            if st is None:
                continue
            prev = self._last.get(peer_id)
            baselines[peer_id] = (key, st.rx_bytes, st.tx_bytes)
            rx = tx = 0
            if prev is not None and prev[0] == key:
                rx, tx = st.rx_bytes - prev[1], st.tx_bytes - prev[2]
                if rx < 0 or tx < 0:  # counters went back: WireGuard (or the container) restarted
                    rx = tx = 0
            if st.is_online or rx or tx:
                rows.append({"peer_id": peer_id, "ts": now, "rx_bytes": rx, "tx_bytes": tx,
                             "connected": bool(st.is_online)})
        try:
            _insert_samples(db, rows)
        except IntegrityError:
            # A device was deleted between the query and the insert: drop it and retry once.
            db.rollback()
            alive = _existing_peers(db, list(baselines))
            rows = [r for r in rows if r["peer_id"] in alive]
            baselines = {pid: v for pid, v in baselines.items() if pid in alive}
            _insert_samples(db, rows)
        # Devices no longer in WireGuard are forgotten: a new baseline when they come back.
        self._last = baselines
        return len(rows)

    def tick(self, db: Session, statuses: dict, now: datetime | None = None) -> None:
        now = now or _now()
        if statuses:
            self._warned_empty = False
            self.sample(db, statuses, now)
        elif not self._warned_empty:
            # Not this node's job, or WireGuard is down: writing "offline" for everyone would be a lie.
            logger.warning("Peer metrics: WireGuard reports no peers on this node; not sampling "
                           "(in HA, is the leader the node that holds the VPN address?)")
            self._warned_empty = True
        self._rolled = rollup(db, now, self._rolled)
        if self._purged_at is None or now - self._purged_at >= PURGE_EVERY:
            purge(db, now)
            self._purged_at = now


def _insert_samples(db: Session, rows: list[dict]) -> None:
    if rows:
        db.execute(insert(PeerMetricSample), rows)
    db.commit()


def _existing_peers(db: Session, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    return {pid for (pid,) in db.query(Peer.id).filter(Peer.id.in_(ids)).all()}


def rollup(db: Session, now: datetime, since_hour: datetime | None = None) -> datetime:
    """(Re)compute the hourly rows from `since_hour` (this process's last rollup) to the current hour.

    Without `since_hour` (first round of a process) it starts at the newest stored hour that is
    not in the future. It never goes back to an hour whose raw samples may be partly purged
    (the oldest complete one is _hour(now - 48 h) + 1 h). Returns the current hour.
    """
    current = _hour(now)
    complete = _hour(now - RAW_RETENTION) + HOUR
    if since_hour is None:
        since_hour = db.query(func.max(PeerMetricHourly.hour)).filter(PeerMetricHourly.hour <= current).scalar()
        if since_hour is None:
            first = db.query(func.min(PeerMetricSample.ts)).filter(PeerMetricSample.ts >= complete).scalar()
            if first is None:
                return current
            since_hour = _hour(first)
    start = min(max(since_hour, complete), current)
    try:
        _rollup_hours(db, start, current)
    except IntegrityError:  # a device was deleted meanwhile: its samples went with it, so once more
        db.rollback()
        _rollup_hours(db, start, current)
    return current


def _rollup_hours(db: Session, start: datetime, current: datetime) -> None:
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

def resolve_zone(name: str | None) -> tuple[str, ZoneInfo]:
    """The browser's IANA zone, or UTC when it is missing or unknown here."""
    if name:
        try:
            return name, ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return "UTC", ZoneInfo("UTC")


def _bounds(range_key: str, now_s: int, step: int, zone: ZoneInfo) -> list[int]:
    """Bucket boundaries (epoch seconds, n + 1 of them); the last bucket holds `now`.

    Up to 24 h: fixed buckets (never shorter than the sample interval) aligned to the epoch.
    7/30 days: 6 h / 1 day in the viewer's time zone (local midnight; 23 or 25 h around DST).
    """
    span, size, _ = RANGES[range_key]
    if range_key in ("1h", "24h"):
        size = max(size, step)
        n = span // size
        end = (now_s // size + 1) * size
        return [end - (n - i) * size for i in range(n + 1)]
    local = datetime.fromtimestamp(now_s, zone)
    hours = size // 3600
    current = local.replace(hour=(local.hour // hours) * hours if hours < 24 else 0, minute=0, second=0, microsecond=0)
    n = span // size
    delta = timedelta(hours=hours)
    # Same-zone aware arithmetic is wall-clock arithmetic: local midnights stay midnights.
    return [int((current - (n - 1 - i) * delta).timestamp()) for i in range(n + 1)]


def series(db: Session, peer: Peer, range_key: str, now: datetime | None = None, tz: str | None = None) -> dict:
    """Buckets (ts, rx, tx, connected_ratio) and totals for one device over a range."""
    now = now or _now()
    _, _, source = RANGES[range_key]
    tz_name, zone = resolve_zone(tz)
    step = interval()
    now_s = _epoch(now)
    bounds = _bounds(range_key, now_s, step, zone)
    n = len(bounds) - 1
    lo, hi = _from_epoch(bounds[0]), _from_epoch(bounds[-1])
    rx = [0] * n
    tx = [0] * n
    conn = [0] * n

    if source == "raw":
        col = PeerMetricSample.ts
        rows = db.query(col, PeerMetricSample.rx_bytes, PeerMetricSample.tx_bytes, PeerMetricSample.connected).filter(
            PeerMetricSample.peer_id == peer.id, col >= lo, col < hi).all()
        data = ((ts, r, t, 1 if c else 0) for ts, r, t, c in rows)
        newest = db.query(func.max(col)).scalar()
        newest_s = _epoch(newest) + step if newest is not None else None
    else:
        col = PeerMetricHourly.hour
        rows = db.query(col, PeerMetricHourly.rx_bytes, PeerMetricHourly.tx_bytes,
                        PeerMetricHourly.connected_samples).filter(
            PeerMetricHourly.peer_id == peer.id, col >= lo, col < hi).all()
        data = iter(rows)
        newest = db.query(func.max(col)).filter(col <= now).scalar()
        newest_s = _epoch(newest) + 3600 if newest is not None else None
    for ts, r, t, c in data:
        i = bisect_right(bounds, _epoch(ts)) - 1
        if 0 <= i < n:
            rx[i] += int(r or 0)
            tx[i] += int(t or 0)
            conn[i] += int(c or 0)

    # Before the first stored data (on this server) or the device's creation, and after the newest
    # round (the current bucket until it gets its sample), there is nothing to say: null, not "offline".
    first = db.query(func.min(col)).scalar()
    since_s = None
    if first is not None:
        since_s = _epoch(first)
        if peer.created_at is not None:
            since_s = max(since_s, _epoch(peer.created_at))
    data_end = min(now_s, newest_s) if newest_s is not None else now_s

    buckets = []
    covered_total = 0
    conn_total = 0
    for i in range(n):
        b_start, b_end = bounds[i], bounds[i + 1]
        covered = 0
        if since_s is not None:
            covered = min(b_end, data_end) - max(b_start, since_s)
        ratio = None
        if covered > 0:
            ratio = min(1.0, conn[i] * step / covered)
            covered_total += covered
            conn_total += conn[i]
        buckets.append({"ts": datetime.fromtimestamp(b_start, timezone.utc), "rx": rx[i], "tx": tx[i],
                        "connected_ratio": None if ratio is None else round(ratio, 4)})

    return {
        "range": range_key,
        "tz": tz_name,
        "bucket_seconds": bounds[1] - bounds[0] if range_key in ("1h", "24h") else RANGES[range_key][1],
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


def totals_24h(db: Session, peer_ids: list[int], now: datetime | None = None) -> dict[int, tuple[int, int]]:
    """peer_id → (rx, tx) over the last 24 hourly rows (the current hour included) of these devices:
    one grouped query served by the (peer_id, hour) primary key."""
    if not peer_ids:
        return {}
    since = _hour(now or _now()) - timedelta(hours=23)
    rows = db.query(PeerMetricHourly.peer_id, func.sum(PeerMetricHourly.rx_bytes),
                    func.sum(PeerMetricHourly.tx_bytes)).filter(
        PeerMetricHourly.peer_id.in_(peer_ids), PeerMetricHourly.hour >= since,
    ).group_by(PeerMetricHourly.peer_id).all()
    return {pid: (int(r or 0), int(t or 0)) for pid, r, t in rows}
