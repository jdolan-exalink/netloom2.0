"""Flow logs (docs/FLOW-LOGS.md): connections opened by VPN devices, from conntrack events on the hub.

`conntrack -E -e NEW,DESTROY -o timestamp,id` prints one line per event; parse_event turns it
into a FlowEvent, the Resolver says which device an address belongs to and the FlowRecorder
writes them in batches: NEW opens a row, DESTROY closes it with the byte counters.
"""
import ipaddress
import json
import re
from collections import OrderedDict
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
    """Which device an address belongs to: its tunnel IP, or a site's LAN (most specific wins)."""

    def __init__(self, db: Session):
        from app.models.overlay import Overlay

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
                    self.networks.append((ipaddress.ip_network(str(value).strip(), strict=False), ref))
                except ValueError:
                    continue
        self.networks.sort(key=lambda item: item[0].prefixlen, reverse=True)
        cfg = db.query(ServerConfig).first()
        hubs = [cfg.address if cfg else None] + [o.address for o in db.query(Overlay).all()]
        self.hub_ips = {h for h in (_host(a) for a in hubs) if h}

    def resolve(self, ip: str) -> PeerRef | None:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return None
        for network, ref in self.networks:
            if addr.version == network.version and addr in network:
                return ref
        return None


class FlowRecorder:
    """Buffers events and writes them in batches. Remembers open flows (ct_id → row) up to max_open."""

    def __init__(self, max_open: int = MAX_OPEN):
        self.max_open = max_open
        self._pending: list[FlowEvent] = []
        self._open: OrderedDict[int, FlowLog | int] = OrderedDict()

    def add(self, event: FlowEvent | None) -> None:
        if event is not None:
            self._pending.append(event)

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

    def flush(self, db: Session, resolver: Resolver) -> int:
        events, self._pending = self._pending, []
        written = 0
        for ev in events:
            if ev.kind == "DESTROY" and ev.ct_id in self._open:
                held = self._open.pop(ev.ct_id)
                row = held if isinstance(held, FlowLog) else db.get(FlowLog, held)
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
                self._open[ev.ct_id] = row
                while len(self._open) > self.max_open:
                    self._open.popitem(last=False)  # forgotten: stays open in the database
            else:
                self._close(row, ev)  # started before the collector: no start time
            db.add(row)
            written += 1
        if written:
            db.flush()
            for ct_id, held in list(self._open.items()):
                if isinstance(held, FlowLog):
                    self._open[ct_id] = held.id
            db.commit()
        return written


def purge(db: Session, retention_days: int, now: datetime | None = None) -> int:
    """Delete flows that ended (or, if still open, started) before the retention window."""
    cutoff = (now or _now()) - timedelta(days=retention_days)
    count = db.query(FlowLog).filter(or_(
        FlowLog.ended_at < cutoff,
        and_(FlowLog.ended_at.is_(None), FlowLog.started_at < cutoff),
    )).delete(synchronize_session=False)
    db.commit()
    return count
