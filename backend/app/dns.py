"""A small DNS server for the VPN: authoritative for <vpn_domain>, forwarding the rest.

Listens on UDP 53 at the hub's tunnel addresses only (never on public interfaces, so it is
not an open resolver): the default overlay's (wg0) and, with multi-network, every enabled
extra overlay's (wg1, ...). Each listener answers from its own zone: wg0 serves the Default
organization's names, an overlay serves only its own peers and its organization's records.
Answers A/AAAA from the zone, NXDOMAIN for unknown names inside the domain, and relays every
other question to the upstream resolvers.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import struct
import threading
from concurrent.futures import ThreadPoolExecutor

from app.services.dns_service import Zone

logger = logging.getLogger(__name__)

A, AAAA, ANY = 1, 28, 255
TTL = 30
IP_FREEBIND = 15  # Linux: bind to the tunnel address before wg0 is up


def parse_question(msg: bytes) -> tuple[str, int, int] | None:
    """(name, qtype, end offset of the question) of a standard query; None if malformed."""
    if len(msg) < 12:
        return None
    flags, qd = struct.unpack("!H", msg[2:4])[0], struct.unpack("!H", msg[4:6])[0]
    if flags & 0x8000 or qd != 1:
        return None
    labels, i = [], 12
    while True:
        if i >= len(msg):
            return None
        n = msg[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 or i + 1 + n > len(msg):
            return None
        labels.append(msg[i + 1:i + 1 + n].decode("ascii", "replace").lower())
        i += 1 + n
    if i + 4 > len(msg):
        return None
    qtype, _qclass = struct.unpack("!HH", msg[i:i + 4])
    return ".".join(labels), qtype, i + 4


def answer(msg: bytes, zone: Zone) -> bytes | None:
    """The reply for a question inside the zone; None when it must be forwarded."""
    q = parse_question(msg)
    if not q:
        return None
    name, qtype, end = q
    if name != zone.domain and not name.endswith("." + zone.domain):
        return None
    addresses = zone.names.get(name)
    records = []
    for a in addresses or []:
        ip = ipaddress.ip_address(a)
        kind = A if ip.version == 4 else AAAA
        if qtype in (kind, ANY):
            records.append(struct.pack("!HHHIH", 0xC00C, kind, 1, TTL, len(ip.packed)) + ip.packed)
    rcode = 0 if addresses is not None or name == zone.domain else 3  # NXDOMAIN
    flags = 0x8000 | 0x0400 | (msg[2] & 0x01) << 8 | 0x0080 | rcode  # QR, AA, RD copied, RA
    header = msg[:2] + struct.pack("!HHHHH", flags, 1, len(records), 0, 0)
    return header + msg[12:end] + b"".join(records)


def servfail(msg: bytes) -> bytes:
    q = parse_question(msg)
    end = q[2] if q else 12
    flags = 0x8000 | (msg[2] & 0x01) << 8 | 0x0080 | 2
    return msg[:2] + struct.pack("!HHHHH", flags, 1 if q else 0, 0, 0, 0) + (msg[12:end] if q else b"")


def system_upstreams(path: str = "/etc/resolv.conf") -> list[str]:
    try:
        with open(path) as f:
            return [line.split()[1] for line in f if line.startswith("nameserver") and len(line.split()) > 1]
    except OSError:
        return []


def forward(msg: bytes, upstreams: list[str], timeout: float = 2.0, port: int = 53) -> bytes:
    for server in upstreams:
        try:
            family = socket.AF_INET6 if ":" in server else socket.AF_INET
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                s.sendto(msg, (server, port))
                reply, _ = s.recvfrom(4096)
                if reply[:2] == msg[:2]:
                    return reply
        except OSError:
            continue
    return servfail(msg)


def resolve(msg: bytes, zone: Zone, src_ip: str, upstreams_fn, timeout: float = 2.0, port: int = 53) -> bytes:
    """The zone's own names first; then split DNS (a rule for the name that applies to the
    asking device: only its servers, SERVFAIL if they fail); else the upstreams."""
    from app.services.dns_service import forward_for

    reply = answer(msg, zone)
    if reply is not None:
        return reply
    q = parse_question(msg)
    servers = forward_for(zone, q[0], src_ip) if q and zone.forwards else None
    if servers is not None:
        servers = [s for s in servers if s not in _listen_ips()]  # never forward to ourselves (loop)
        if not servers:
            return servfail(msg)
    extra = {"port": port} if port != 53 else {}
    return forward(msg, servers if servers else upstreams_fn(), timeout=timeout, **extra)


class DnsServer:
    def __init__(self, bind_ip: str, zone_fn, upstreams_fn, port: int = 53) -> None:
        self.bind_ip, self.port = bind_ip, port
        self.zone_fn, self.upstreams_fn = zone_fn, upstreams_fn
        self.pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="dns")
        family = socket.AF_INET6 if ":" in bind_ip else socket.AF_INET
        self.sock = socket.socket(family, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.setsockopt(socket.SOL_IP, IP_FREEBIND, 1)
        except OSError:
            pass
        self.sock.bind((bind_ip, port))
        self.port = self.sock.getsockname()[1]
        self.running = True

    def handle(self, msg: bytes, addr) -> None:
        try:
            reply = resolve(msg, self.zone_fn(), addr[0], self.upstreams_fn)
            self.sock.sendto(reply, addr)
        except Exception as e:  # noqa: BLE001 — one bad query never stops the server
            logger.warning("dns: %s", e)

    def serve_forever(self) -> None:
        while self.running:
            try:
                msg, addr = self.sock.recvfrom(4096)
            except OSError:
                return
            if not self.running:
                return
            self.pool.submit(self.handle, msg, addr)

    def start(self) -> "DnsServer":
        self.thread = threading.Thread(target=self.serve_forever, daemon=True, name=f"dns-{self.bind_ip}")
        self.thread.start()
        return self

    def stop(self) -> None:
        """Close the socket; shutdown() wakes the thread blocked in recvfrom on Linux."""
        self.running = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        self.pool.shutdown(wait=False)


# Set by app.serve: only the real server process listens (never tests or one-off scripts).
AUTOSTART = False
PORT = 53
_running: "DnsServer | None" = None  # the default overlay's (wg0) listener
_overlays: "dict[int, DnsServer]" = {}  # extra overlays' listeners, by overlay id
_lock = threading.Lock()


def start_from_db() -> None:
    """Started by app.serve, and again whenever DNS settings or overlays change.

    Idempotent. The wg0 listener behaves as it always did: it starts when DNS is on and,
    once listening, is left alone. Overlay listeners follow the database: one per enabled
    overlay while internal DNS is on; disabled, deleted or re-addressed overlays lose theirs.
    """
    global _running
    if not AUTOSTART:
        return
    with _lock:
        if _running is None:
            _running = _start()
        try:
            _sync_overlays()
        except Exception as e:  # noqa: BLE001 — never let an overlay break the caller
            logger.warning("dns: overlay listeners: %s", e)


def wanted_overlay_listeners(db) -> dict[int, str]:
    """overlay id → hub address to listen on. Empty while internal DNS is off."""
    from app.models.overlay import Overlay
    from app.models.server_config import ServerConfig

    cfg = db.query(ServerConfig).first()
    if not cfg or not cfg.dns_enabled:
        return {}
    return {o.id: str(ipaddress.ip_interface(o.address).ip)
            for o in db.query(Overlay).filter(Overlay.enabled == True).order_by(Overlay.id).all()}  # noqa: E712


def _listen_ips() -> set[str]:
    ips = {s.bind_ip for s in _overlays.values()}
    if _running is not None:
        ips.add(_running.bind_ip)
    return ips


def _upstreams() -> list[str]:
    from app.database import SessionLocal
    from app.models.server_config import ServerConfig

    db = SessionLocal()
    try:
        cfg = db.query(ServerConfig).first()
        configured = [s.strip() for s in ((cfg.dns_upstream if cfg else "") or "").split(",") if s.strip()]
    finally:
        db.close()
    mine = _listen_ips()  # never forward to ourselves
    return [s for s in configured or system_upstreams() if s not in mine] or ["1.1.1.1"]


def _sync_overlays() -> None:
    from app.database import SessionLocal
    from app.services.dns_service import ZoneCache, build_overlay_zone

    global _overlays
    db = SessionLocal()
    try:
        wanted = wanted_overlay_listeners(db)
    finally:
        db.close()
    current = dict(_overlays)  # copy-on-write: DNS threads read _overlays without the lock
    for oid, server in list(current.items()):
        if wanted.get(oid) != server.bind_ip:
            server.stop()
            del current[oid]
            print(f"==> Internal DNS stopped on udp://{server.bind_ip}:{server.port} (overlay {oid})")
    for oid, bind in wanted.items():
        if oid in current:
            continue
        cache = ZoneCache(SessionLocal, build=lambda db, oid=oid: build_overlay_zone(db, oid))
        try:
            current[oid] = DnsServer(bind, cache.get, _upstreams, port=PORT).start()
            print(f"==> Internal DNS on udp://{bind}:{PORT} (overlay {oid})")
        except OSError as e:
            print(f"==> Internal DNS unavailable on {bind}:{PORT} (overlay {oid}): {e}")
    _overlays = current


def _start() -> "DnsServer | None":
    from app.database import SessionLocal
    from app.models.server_config import ServerConfig
    from app.services.dns_service import ZoneCache, hub_ip

    db = SessionLocal()
    try:
        cfg = db.query(ServerConfig).first()
        if not cfg or not cfg.dns_enabled:
            print("==> Internal DNS is off")
            return None
        bind = hub_ip(cfg)
    finally:
        db.close()

    cache = ZoneCache(SessionLocal)
    try:
        server = DnsServer(bind, cache.get, _upstreams, port=PORT).start()
        print(f"==> Internal DNS on udp://{bind}:{PORT}")
        return server
    except OSError as e:
        print(f"==> Internal DNS unavailable on {bind}:{PORT}: {e}")
        return None
