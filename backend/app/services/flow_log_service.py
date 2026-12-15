"""Flow logs (docs/FLOW-LOGS.md): connections opened by VPN devices, from conntrack events on the hub.

`conntrack -E -e NEW,DESTROY -o timestamp,id` prints one line per event; parse_event turns it
into a FlowEvent, the Resolver says which device an address belongs to and the FlowRecorder
writes them in batches: NEW opens a row, DESTROY closes it with the byte counters.
"""
import asyncio
import ipaddress
import json
import logging
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.flow_log import FlowLog
from app.models.peer import Peer
from app.models.server_config import ServerConfig

MAX_OPEN = 50_000
HUB_DNS_PORT = 53

_KIND = re.compile(r"\[(NEW|DESTROY)\]")
_STAMP = re.compile(r"^\s*\[(\d+(?:\.\d+)?)\]")
_PAIR = re.compile(r"(\w[\w-]*)=(\S+)")


@dataclass
class FlowEvent:
    kind: str
    ct_id: int
    protocol: str
    src: str
    dst: str
    sport: int | None = None
    dport: int | None = None
    packets_out: int | None = None
    bytes_out: int | None = None
    packets_in: int | None = None
    bytes_in: int | None = None
    at: datetime | None = None


def _utc(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_event(line: str) -> FlowEvent | None:
    """One `conntrack -E -o timestamp,id` line → FlowEvent; anything else → None (never raises)."""
    try:
        kind = _KIND.search(line or "")
        if not kind:
            return None
        rest = line[kind.end():].split()
        if not rest:
            return None
        protocol = rest[0].lower()
        pairs = _PAIR.findall(" ".join(rest[1:]))
        # The original tuple runs until the second src=; the reply tuple follows.
        src_seen = [i for i, (k, _) in enumerate(pairs) if k == "src"]
        if not src_seen:
            return None
        cut = src_seen[1] if len(src_seen) > 1 else len(pairs)
        orig = dict(reversed(pairs[:cut]))  # first occurrence wins
        reply = dict(reversed(pairs[cut:]))
        ids = [v for k, v in pairs if k == "id"]
        ct_id = _int(ids[-1]) if ids and len(src_seen) > 1 else None  # conntrack's id is the last one
        src, dst = orig.get("src"), orig.get("dst")
        if ct_id is None or not src or not dst:
            return None
        ipaddress.ip_address(src)
        ipaddress.ip_address(dst)
        stamp = _STAMP.match(line)
        return FlowEvent(
            kind=kind.group(1), ct_id=ct_id, protocol=protocol, src=src, dst=dst,
            sport=_int(orig.get("sport")), dport=_int(orig.get("dport")),
            packets_out=_int(orig.get("packets")), bytes_out=_int(orig.get("bytes")),
            packets_in=_int(reply.get("packets")), bytes_in=_int(reply.get("bytes")),
            at=_utc(float(stamp.group(1))) if stamp else None,
        )
    except (ValueError, OverflowError, OSError):
        return None


@dataclass(frozen=True)
class PeerRef:
    peer_id: int
    peer_name: str
    org_id: int
    user_id: int | None


def _host(address: str | None) -> str | None:
    try:
        return str(ipaddress.ip_interface(address.strip()).ip) if address else None
    except ValueError:
        return None


class Resolver:
    """Which device an address belongs to: its tunnel IP, or a site's LAN (most specific wins).

    Single addresses (every device's /32) are a dict lookup; only site LANs are scanned.
    """

    def __init__(self, db: Session):
        from app.models.overlay import Overlay

        self.hosts: dict[str, PeerRef] = {}
        self.networks: list[tuple[ipaddress._BaseNetwork, PeerRef]] = []
        for peer in db.query(Peer).filter(Peer.is_system == False).all():  # noqa: E712
            ref = PeerRef(peer.id, peer.name, peer.org_id, peer.user_id)
            ranges = [peer.assigned_ip]
            if peer.peer_type == "branch_office" and peer.remote_subnets:
                try:
                    ranges += list(json.loads(peer.remote_subnets) or [])
                except (TypeError, ValueError):
                    pass
            for value in ranges:
                try:
                    network = ipaddress.ip_network(str(value).strip(), strict=False)
                except ValueError:
                    continue
                if network.num_addresses == 1:
                    self.hosts[str(network.network_address)] = ref
                else:
                    self.networks.append((network, ref))
        self.networks.sort(key=lambda item: item[0].prefixlen, reverse=True)
        cfg = db.query(ServerConfig).first()
        hubs = [cfg.address if cfg else None] + [o.address for o in db.query(Overlay).all()]
        self.hub_ips = {h for h in (_host(a) for a in hubs) if h}

    def resolve(self, ip: str) -> PeerRef | None:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return None
        ref = self.hosts.get(str(addr))
        if ref is not None:
            return ref
        for network, ref in self.networks:
            if addr.version == network.version and addr in network:
                return ref
        return None


class FlowRecorder:
    """Buffers events and writes them in batches. Remembers open flows (ct_id → row id) up to max_open.

    add/add_line may be called from the event loop while flush runs in a worker thread (deque).
    A batch that fails is rolled back and retried once with the next flush.
    """

    def __init__(self, max_open: int = MAX_OPEN):
        self.max_open = max_open
        self._pending: deque = deque()
        self._retry: list[FlowEvent] = []
        self._open: OrderedDict[int, int] = OrderedDict()

    def add(self, event: FlowEvent | None) -> None:
        if event is not None:
            self._pending.append(event)

    def add_line(self, line: str) -> None:
        """Raw conntrack line; parsed in flush (off the event loop)."""
        self._pending.append(line)

    def _take(self) -> list[FlowEvent]:
        events = []
        while True:
            try:
                item = self._pending.popleft()
            except IndexError:
                return events
            event = parse_event(item) if isinstance(item, str) else item
            if event is not None:
                events.append(event)

    def _wanted(self, ev: FlowEvent, resolver: Resolver) -> PeerRef | None:
        ref = resolver.resolve(ev.src)
        if ref is None:
            return None
        if ev.dst in resolver.hub_ips and ev.dport == HUB_DNS_PORT:
            return None  # the hub's own DNS: noise, one row per lookup
        return ref

    @staticmethod
    def _close(row: FlowLog, ev: FlowEvent) -> None:
        row.ended_at = ev.at or _now()
        row.bytes_out, row.bytes_in = ev.bytes_out, ev.bytes_in
        row.packets_out, row.packets_in = ev.packets_out, ev.packets_in

    @staticmethod
    def _open_row_in_db(db: Session, ev: FlowEvent) -> FlowLog | None:
        """An open row for this connection from before a restart (or a failed batch).

        The tuple must match too: conntrack reuses ids.
        """
        return (db.query(FlowLog)
                .filter(FlowLog.ct_id == ev.ct_id, FlowLog.ended_at.is_(None), FlowLog.protocol == ev.protocol,
                        FlowLog.src_ip == ev.src, FlowLog.dst_ip == ev.dst,
                        FlowLog.src_port.is_(ev.sport) if ev.sport is None else FlowLog.src_port == ev.sport,
                        FlowLog.dst_port.is_(ev.dport) if ev.dport is None else FlowLog.dst_port == ev.dport)
                .order_by(FlowLog.id.desc()).first())

    def flush(self, db: Session, resolver: Resolver) -> int:
        retrying = bool(self._retry)
        events = self._retry + self._take()
        self._retry = []
        try:
            return self._write(db, resolver, events)
        except Exception:
            db.rollback()
            self._open = OrderedDict((k, v) for k, v in self._open.items() if isinstance(v, int))
            if not retrying:
                self._retry = events  # once: a batch that fails twice is dropped
            raise

    def _write(self, db: Session, resolver: Resolver, events: list[FlowEvent]) -> int:
        written = 0
        new_rows: dict[int, FlowLog] = {}
        for ev in events:
            if ev.kind == "DESTROY":
                row = new_rows.pop(ev.ct_id, None)
                held = self._open.pop(ev.ct_id, None)
                if row is None and isinstance(held, int):
                    row = db.get(FlowLog, held)
                if row is None:
                    row = self._open_row_in_db(db, ev)
                if row is not None:
                    self._close(row, ev)
                    written += 1
                    continue
            ref = self._wanted(ev, resolver)
            if ref is None:
                continue
            row = FlowLog(
                org_id=ref.org_id, peer_id=ref.peer_id, peer_name=ref.peer_name, user_id=ref.user_id,
                protocol=ev.protocol, src_ip=ev.src, src_port=ev.sport, dst_ip=ev.dst, dst_port=ev.dport,
                ct_id=ev.ct_id,
            )
            if ev.kind == "NEW":
                row.started_at = ev.at or _now()
                row.sort_at = row.started_at
                self._open.pop(ev.ct_id, None)  # a reused id goes to the back of the eviction order
                self._open[ev.ct_id] = row
                new_rows[ev.ct_id] = row
                while len(self._open) > self.max_open:
                    _, evicted = self._open.popitem(last=False)  # forgotten: stays open in the database
                    if isinstance(evicted, FlowLog):
                        new_rows = {k: v for k, v in new_rows.items() if v is not evicted}
            else:
                self._close(row, ev)  # started before the collector: no start time
                row.sort_at = row.ended_at
            db.add(row)
            written += 1
        if written:
            db.flush()
            for ct_id, row in new_rows.items():
                if self._open.get(ct_id) is row:
                    self._open[ct_id] = row.id
            db.commit()
        return written


def purge(db: Session, retention_days: int, now: datetime | None = None) -> int:
    """Delete flows that ended (or, if still open, started) before the retention window."""
    cutoff = (now or _now()) - timedelta(days=retention_days)
    count = db.query(FlowLog).filter(
        FlowLog.sort_at < cutoff,  # indexed prefilter: sort_at is the start, or the end when there is none
        or_(FlowLog.ended_at < cutoff, and_(FlowLog.ended_at.is_(None), FlowLog.started_at < cutoff)),
    ).delete(synchronize_session=False)
    db.commit()
    return count


# ── Collector loop (leader only, while enabled; one per process) ──────────────

logger = logging.getLogger(__name__)

STATUS: dict = {"running": False, "last_error": None}
RESOLVER_TTL = 60.0
PURGE_EVERY = 3600.0
NETLINK_BUFFER = 8 * 1024 * 1024
STDERR_TAIL = 4096
ACCT_SYSCTL = "/proc/sys/net/netfilter/nf_conntrack_acct"
# serve.py runs the app twice (HTTP and HTTPS, one thread and loop each): only one collector may run.
_SINGLETON = threading.Lock()


def conntrack_cmd() -> list[str]:
    return ["conntrack", "-E", "-e", "NEW,DESTROY", "-o", "timestamp,id", "-b", str(NETLINK_BUFFER)]


def _read_settings(session_factory) -> tuple[bool, int]:
    with session_factory() as db:
        cfg = db.query(ServerConfig).first()
        if cfg is None:
            return False, 7
        return bool(cfg.flow_logs_enabled), int(cfg.flow_logs_retention_days or 7)


def _enable_accounting() -> None:
    """Byte counters on DESTROY need nf_conntrack_acct; without it flows are logged with no bytes."""
    try:
        with open(ACCT_SYSCTL) as fh:
            if fh.read().strip() == "1":
                return
        with open(ACCT_SYSCTL, "w") as fh:
            fh.write("1")
    except OSError as exc:
        logger.warning("Flow logs: could not enable %s (%s); bytes will be empty", ACCT_SYSCTL, exc)


def _purge(session_factory, days: int) -> None:
    with session_factory() as db:
        purge(db, days)


class _Purger:
    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.last: float | None = None

    async def maybe(self, days: int) -> None:
        if self.last is not None and time.monotonic() - self.last < PURGE_EVERY:
            return
        self.last = time.monotonic()
        try:
            await asyncio.to_thread(_purge, self.session_factory, days)
        except Exception:  # noqa: BLE001
            logger.exception("Flow logs: purge failed")


class _Writer:
    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.recorder = FlowRecorder()
        self.resolver: Resolver | None = None
        self.resolver_at = 0.0

    def flush(self) -> None:
        with self.session_factory() as db:
            try:
                if self.resolver is None or time.monotonic() - self.resolver_at >= RESOLVER_TTL:
                    self.resolver, self.resolver_at = Resolver(db), time.monotonic()
                self.recorder.flush(db, self.resolver)
            except Exception:  # noqa: BLE001  never let one bad batch stop the collector
                self.resolver = None  # a deleted device or org may be what failed: reload
                logger.exception("Flow logs: could not write a batch (retried once with the next one)")


async def _settings_if_wanted(session_factory, is_leader) -> tuple[bool, int]:
    enabled, days = await asyncio.to_thread(_read_settings, session_factory)
    return (enabled and await is_leader()), days


def _last_line(tail: bytearray) -> str:
    lines = [line for line in tail.decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


async def _run_process(session_factory, is_leader, purger: _Purger, flush_every: float,
                       check_every: float) -> str | None:
    """Run conntrack until it dies (→ error text) or the feature/leadership goes away (→ None).

    stdout and stderr are read by their own tasks so neither pipe ever fills, and writing a batch
    to the database never stops the reading.
    """
    proc = await asyncio.create_subprocess_exec(
        *conntrack_cmd(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    STATUS.update(running=True, last_error=None)
    writer = _Writer(session_factory)
    tail = bytearray()

    async def read_out():
        while True:
            line = await proc.stdout.readline()
            if not line:
                return
            writer.recorder.add_line(line.decode("utf-8", "replace"))

    async def read_err():
        while True:
            chunk = await proc.stderr.read(4096)
            if not chunk:
                return
            tail.extend(chunk)
            del tail[:-STDERR_TAIL]
            line = _last_line(tail)
            if line:
                STATUS["last_error"] = line[:500]  # e.g. ENOBUFS: events are being lost

    reader = asyncio.create_task(read_out())
    drainer = asyncio.create_task(read_err())
    last_check = time.monotonic()
    died = False
    try:
        while True:
            done, _ = await asyncio.wait({reader}, timeout=flush_every)
            await asyncio.to_thread(writer.flush)
            if done:
                died = True
                break
            if time.monotonic() - last_check >= check_every:
                last_check = time.monotonic()
                wanted, days = await _settings_if_wanted(session_factory, is_leader)
                if not wanted:
                    break
                await purger.maybe(days)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        code = await proc.wait()
        reader.cancel()
        await asyncio.wait({drainer}, timeout=1)
        drainer.cancel()
        await asyncio.to_thread(writer.flush)
        STATUS["running"] = False
    if not died:
        return None
    err = _last_line(tail)
    return f"conntrack terminó (código {code}){': ' + err if err else ''}"[:500]


async def run_collector(session_factory, is_leader, *, flush_every: float = 2.0, check_every: float = 10.0,
                        retry_after: float = 30.0, max_cycles: int | None = None) -> None:
    """Background loop (main.watch_flows). Never raises except on cancellation."""
    if not _SINGLETON.acquire(blocking=False):
        return  # another server thread of this process already collects
    try:
        purger = _Purger(session_factory)
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            try:
                enabled, days = await asyncio.to_thread(_read_settings, session_factory)
                leader = await is_leader()
                if leader:
                    await purger.maybe(days)  # retention applies even with the feature off
                if not (enabled and leader):
                    STATUS["running"] = False
                    await asyncio.sleep(check_every)
                    continue
                await asyncio.to_thread(_enable_accounting)
                error = await _run_process(session_factory, is_leader, purger, flush_every, check_every)
                if error is None:
                    continue
                STATUS["last_error"] = error
                logger.warning("Flow logs: %s", error)
            except asyncio.CancelledError:
                STATUS["running"] = False
                raise
            except Exception as exc:  # noqa: BLE001
                STATUS.update(running=False, last_error=f"{type(exc).__name__}: {exc}"[:500])
                logger.exception("Flow logs collector failed")
            await asyncio.sleep(retry_after)
    finally:
        _SINGLETON.release()
