"""Domain destinations of resources: resolution by the leader (docs/DESTINOS-DOMINIO.md).

Exact names are resolved here, in the background loop `watch_domains` (app.main), and only on
the leader. Request handlers and the policy compiler never resolve: handlers mark a domain as
due and wake the loop; the compiler reads `IpGroupDomain.resolved_ips`.

A minimal DNS client (no extra dependency) asks for A and AAAA (EDNS0, 1232 bytes; TCP when the
answer is truncated) with the servers of the organization's split DNS rule that covers the name,
else the hub's upstream resolvers. It follows the CNAME chain from the question and reads the
TTL, bounded to [MIN_TTL, MAX_TTL].

What an answer may open is screened (`screen`): never loopback, link-local (cloud metadata),
multicast, reserved or broadcast addresses, the hub itself, its endpoint or the VPN subnets;
private ranges only when the organization's own DNS answered or the admin trusts the public one.
Round-robin and CDN answers are kept for a grace window, so rotating answers do not churn rules.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import secrets
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.ip_group import IpGroup, IpGroupDomain

logger = logging.getLogger(__name__)

A, AAAA, CNAME, OPT = 1, 28, 5, 41
MIN_TTL = 60
MAX_TTL = 3600
DEFAULT_TTL = 300
MIN_GRACE = 600  # seconds an IPv4 seen in an answer stays applied (at least 2x the TTL)
RETRY_AFTER_FAILURE = 60  # seconds
KEEP_LAST_GOOD = timedelta(hours=24)
MAX_IPS = 32
MAX_DOMAINS_PER_ORG = 500
BATCH = 200  # domains per pass
PASS_BUDGET = 20.0  # seconds a pass may spend resolving; the rest stays due for the next one
WORKERS = 8
MANUAL_COOLDOWN = 30.0  # seconds between two "resolve now" of the same resource
QUERY_TIMEOUT = 2.0
EDNS_PAYLOAD = 1232

PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")]

# Set by "resolve now" and by new domains: the loop runs early instead of waiting its interval.
wake = threading.Event()


class ResolveError(Exception):
    """A name could not be resolved; the message is shown to the admin."""


class TooSoon(Exception):
    """"Resolve now" for the same resource again within MANUAL_COOLDOWN."""


@dataclass(frozen=True)
class Answer:
    ips: list[str]
    ttl: int | None = None
    truncated: bool = False  # the server truncated it and TCP failed: may be partial


# ── DNS client ──────────────────────────────────────────────────────────────

def _encode_name(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.strip(".").split(".")) + b"\0"


def build_query(name: str, qtype: int, qid: int | None = None) -> bytes:
    """A recursive query for one name (ASCII, already IDNA-encoded) with an EDNS0 OPT record."""
    qid = secrets.randbits(16) if qid is None else qid
    header = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 1)
    opt = b"\0" + struct.pack("!HHIH", OPT, EDNS_PAYLOAD, 0, 0)
    return header + _encode_name(name) + struct.pack("!HH", qtype, 1) + opt


def _read_name(msg: bytes, i: int) -> tuple[str, int]:
    """(lowercase name, offset after it) of a possibly compressed name starting at i."""
    labels: list[str] = []
    end = None
    jumps = 0
    while True:
        if i >= len(msg):
            raise ResolveError("Respuesta DNS inválida")
        n = msg[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            if i + 1 >= len(msg) or jumps > 32:
                raise ResolveError("Respuesta DNS inválida")
            if end is None:
                end = i + 2
            i = ((n & 0x3F) << 8) | msg[i + 1]
            jumps += 1
            continue
        if n & 0xC0 or i + 1 + n > len(msg):
            raise ResolveError("Respuesta DNS inválida")
        labels.append(msg[i + 1:i + 1 + n].decode("ascii", "replace").lower())
        i += 1 + n
    return ".".join(labels), (end if end is not None else i)


def parse_reply(msg: bytes, qid: int, qname: str, qtype: int) -> tuple[int, list[tuple[str, int]], bool]:
    """(rcode, [(address, ttl)], truncated) of a reply to (qname, qtype).

    The reply must answer that very question. Only A/AAAA records whose owner is the question
    name or a name of the CNAME chain that starts there count (nothing else a server adds).
    """
    if len(msg) < 12:
        raise ResolveError("Respuesta DNS inválida")
    rid, flags, qd, an = struct.unpack("!HHHH", msg[:8])
    if rid != qid or not flags & 0x8000 or qd != 1:
        raise ResolveError("Respuesta DNS que no corresponde a la consulta")
    name, i = _read_name(msg, 12)
    if i + 4 > len(msg):
        raise ResolveError("Respuesta DNS inválida")
    rtype_q, _ = struct.unpack("!HH", msg[i:i + 4])
    if name != qname.strip(".").lower() or rtype_q != qtype:
        raise ResolveError("Respuesta DNS que no corresponde a la consulta")
    i += 4
    rows: list[tuple[str, int, int, bytes, int]] = []  # owner, type, ttl, rdata, rdata offset
    for _ in range(an):
        owner, i = _read_name(msg, i)
        if i + 10 > len(msg):
            raise ResolveError("Respuesta DNS inválida")
        rtype, _rclass, ttl, rdlen = struct.unpack("!HHIH", msg[i:i + 10])
        i += 10
        if i + rdlen > len(msg):
            raise ResolveError("Respuesta DNS inválida")
        rows.append((owner, rtype, ttl, msg[i:i + rdlen], i))
        i += rdlen
    chain = {name}
    grew = True
    while grew:
        grew = False
        for owner, rtype, _ttl, _rdata, at in rows:
            if rtype == CNAME and owner in chain:
                target, _ = _read_name(msg, at)
                if target not in chain:
                    chain.add(target)
                    grew = True
    records: list[tuple[str, int]] = []
    for owner, rtype, ttl, rdata, _at in rows:
        if owner not in chain or rtype != qtype:
            continue
        if rtype == A and len(rdata) == 4:
            records.append((str(ipaddress.IPv4Address(rdata)), ttl))
        elif rtype == AAAA and len(rdata) == 16:
            records.append((str(ipaddress.IPv6Address(rdata)), ttl))
    return flags & 0x000F, records, bool(flags & 0x0200)


def _udp(msg: bytes, server: str, port: int, timeout: float) -> bytes | None:
    """One UDP exchange on a connected socket (only that server's packets count); replies with
    another id are ignored until the timeout."""
    deadline = time.monotonic() + timeout
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        s.connect((server, port))
        s.send(msg)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            s.settimeout(left)
            try:
                reply = s.recv(65535)
            except socket.timeout:
                return None
            if reply[:2] == msg[:2]:
                return reply


def _tcp(msg: bytes, server: str, port: int, timeout: float) -> bytes | None:
    def read(s, n):
        data = b""
        while len(data) < n:
            chunk = s.recv(n - len(data))
            if not chunk:
                return None
            data += chunk
        return data

    with socket.create_connection((server, port), timeout=timeout) as s:
        s.sendall(struct.pack("!H", len(msg)) + msg)
        size = read(s, 2)
        if size is None:
            return None
        reply = read(s, struct.unpack("!H", size)[0])
        return reply if reply is not None and reply[:2] == msg[:2] else None


def _forward(msg: bytes, servers: list[str], timeout: float = QUERY_TIMEOUT, port: int = 53) -> bytes:
    """The first answer of `servers` (UDP; TCP when it comes truncated). Raises ResolveError."""
    for server in servers:
        try:
            reply = _udp(msg, server, port, timeout)
        except OSError:
            continue
        if reply is None:
            continue
        if len(reply) > 3 and reply[2] & 0x02:  # TC: the full answer only fits over TCP
            try:
                full = _tcp(msg, server, port, timeout)
            except OSError:
                full = None
            if full is not None:
                return full
        return reply
    raise ResolveError("Ningún DNS contestó")


_RCODES = {2: "SERVFAIL: el DNS no pudo resolverlo", 3: "NXDOMAIN: el nombre no existe", 5: "REFUSED: el DNS rechazó la consulta"}


def resolve_name(name: str, servers: list[str]) -> Answer:
    """A and AAAA of `name`; the smallest TTL of the records. Raises ResolveError."""
    ips: set[str] = set()
    ttls: list[int] = []
    errors: list[str] = []
    truncated = False
    for qtype in (A, AAAA):
        qid = secrets.randbits(16)
        rcode, records, tc = parse_reply(_forward(build_query(name, qtype, qid), servers), qid, name, qtype)
        truncated = truncated or tc
        if rcode:
            errors.append(_RCODES.get(rcode, f"El DNS contestó con error {rcode}"))
            if rcode == 3:
                break  # the name does not exist: no point asking for AAAA
            continue
        for ip, ttl in records:
            ips.add(ip)
            ttls.append(ttl)
    if not ips:
        raise ResolveError(errors[0] if errors else "El nombre no tiene direcciones (A ni AAAA)")
    return Answer(_ordered(ips), min(ttls) if ttls else None, truncated)


def _ordered(ips) -> list[str]:
    """IPv4 first, each family in numeric order."""
    return [str(a) for a in sorted({ipaddress.ip_address(i) for i in ips}, key=lambda a: (a.version, a))]


# ── Which servers ───────────────────────────────────────────────────────────

def covering_rule(db: Session, org_id: int, name: str):
    """The organization's enabled split DNS rule that covers the name (longest domain wins)."""
    from app.models.dns_forward import DnsForward

    best = None
    for rule in db.query(DnsForward).filter(DnsForward.org_id == org_id, DnsForward.enabled == True).all():  # noqa: E712
        if (name == rule.domain or name.endswith("." + rule.domain)) and (best is None or len(rule.domain) > len(best.domain)):
            best = rule
    return best


def upstreams(db: Session) -> list[str]:
    """The hub's upstream resolvers (as its internal DNS forwards), never its own listeners."""
    from app import dns
    from app.models.server_config import ServerConfig
    from app.services.dns_service import hub_addresses

    mine = hub_addresses(db)
    cfg = db.query(ServerConfig).first()
    configured = [s.strip() for s in ((cfg.dns_upstream if cfg else "") or "").split(",") if s.strip()]
    return [s for s in configured or dns.system_upstreams() if s not in mine] or ["1.1.1.1"]


def servers_for(db: Session, org_id: int, name: str) -> tuple[list[str], bool]:
    """(servers, via an organization rule): the covering split DNS rule's servers, else the hub's
    upstreams. Devices get the same choice in their dns_routes (dns_service._domain_routes)."""
    from app.services.dns_service import hub_addresses

    rule = covering_rule(db, org_id, name)
    if rule is not None:
        mine = hub_addresses(db)
        servers = [s.strip() for s in rule.servers.split(",") if s.strip() and s.strip() not in mine]
        if servers:
            return servers, True
    return upstreams(db), False


# ── What an answer may open ─────────────────────────────────────────────────

@dataclass
class Guard:
    hub: set = field(default_factory=set)
    endpoint: set = field(default_factory=set)
    vpn: list = field(default_factory=list)


def endpoint_host(endpoint: str | None) -> str:
    """The host part of the server endpoint ("vpn.empresa.com", "[2001:db8::1]:51820", ...)."""
    host = (endpoint or "").strip()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else host[1:]
    if host.count(":") == 1:
        host = host.split(":")[0]
    return host


def _addr(value: str):
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def guard_for(db: Session, resolver=None) -> Guard:
    """The addresses no domain may open: the hub's, its endpoint (also its name's addresses, when
    `resolver` is given) and the VPN subnets (wg0 and every overlay)."""
    from app.models.overlay import Overlay
    from app.models.server_config import ServerConfig
    from app.services.dns_service import hub_addresses

    g = Guard()
    g.hub = {a for a in (_addr(x) for x in hub_addresses(db)) if a is not None}
    cfg = db.query(ServerConfig).first()
    if cfg is not None:
        try:
            g.vpn.append(ipaddress.ip_network(cfg.address, strict=False))
        except ValueError:
            pass
        host = endpoint_host(cfg.endpoint)
        literal = _addr(host)
        if literal is not None:
            g.endpoint.add(literal)
        elif "." in host and resolver is not None:
            try:
                g.endpoint.update(a for a in (_addr(x) for x in resolver(host.lower(), upstreams(db)).ips) if a)
            except Exception as exc:  # noqa: BLE001 — the literal checks still hold
                logger.warning("Could not resolve the endpoint %s to keep it out of domains: %s", host, exc)
    for (subnet,) in db.query(Overlay.subnet).all():
        try:
            g.vpn.append(ipaddress.ip_network(subnet, strict=False))
        except ValueError:
            pass
    return g


def screen(ips, guard: Guard, private_ok: bool) -> tuple[list[str], list[dict]]:
    """(kept, dropped [{ip, reason}]) of an answer."""
    kept, dropped = [], []
    for ip in ips:
        a = _addr(ip)
        reason = None
        if a is None:
            reason = "invalid"
        elif a.is_loopback:
            reason = "loopback"
        elif a.is_unspecified:
            reason = "unspecified"
        elif a.is_multicast:
            reason = "multicast"
        elif a.is_link_local:
            reason = "link_local"
        elif a.version == 4 and a == ipaddress.IPv4Address("255.255.255.255"):
            reason = "broadcast"
        elif a.is_reserved:
            reason = "reserved"
        elif a in guard.hub:
            reason = "hub"
        elif a in guard.endpoint:
            reason = "endpoint"
        elif any(a.version == n.version and a in n for n in guard.vpn):
            reason = "vpn"
        elif not private_ok and any(a.version == n.version and a in n for n in PRIVATE):
            reason = "private_public_dns"
        if reason:
            dropped.append({"ip": ip, "reason": reason})
        else:
            kept.append(ip)
    return kept, dropped


def is_screened_out(ip: str, guard: Guard) -> bool:
    """Never route or open: the checks of `screen` that do not depend on who answered."""
    return bool(screen([ip], guard, private_ok=True)[1])


# ── The job ─────────────────────────────────────────────────────────────────

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the DateTime columns


def _bounded(ttl: int | None) -> int:
    if ttl is None:
        return DEFAULT_TTL
    return max(MIN_TTL, min(MAX_TTL, int(ttl)))


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _store_failure(domain: IpGroupDomain, exc: Exception, now: datetime) -> bool:
    before_v4 = set(domain.ipv4)
    domain.last_error = (str(exc) or exc.__class__.__name__)[:300]
    domain.next_resolve_at = now + timedelta(seconds=RETRY_AFTER_FAILURE)
    if domain.ips and (domain.resolved_at is None or now - domain.resolved_at > KEEP_LAST_GOOD):
        # The last good answer is too old to keep trusting it: dropped, and shown as such.
        domain.dropped_ips = json.dumps([{"ip": ip, "reason": "stale"} for ip in domain.ips])
        domain.resolved_ips = "[]"
        domain.seen_ips = "{}"
        domain.resolved_at = None
        logger.warning("Domain %s: no answer for 24 h, its addresses are dropped (%s)", domain.name, exc)
        return bool(before_v4)
    return False


def _store_success(domain: IpGroupDomain, answer: Answer, private_ok: bool, guard: Guard, now: datetime) -> bool:
    """Keep the screened answer; IPv4 seen within the grace window stay. True when the applied
    (IPv4) set changed: AAAA-only changes never re-apply (IPv6 is not applied)."""
    before_v4 = set(domain.ipv4)
    kept, dropped = screen(_ordered(answer.ips), guard, private_ok)
    bounded = _bounded(answer.ttl)
    grace = timedelta(seconds=max(2 * bounded, MIN_GRACE))
    seen = dict(domain.seen)
    for ip in kept:
        if ":" not in ip:
            seen[ip] = now.isoformat()
    if not answer.truncated:  # a truncated answer may be partial: never shrink from it
        seen = {ip: t for ip, t in seen.items()
                if (ts := _parse_time(t)) is not None and now - ts <= grace and not is_screened_out(ip, guard)}
    newest = sorted(seen, key=lambda ip: (-(_parse_time(seen[ip]) or now).timestamp(),
                                          int(ipaddress.ip_address(ip))))[:MAX_IPS]
    seen = {ip: seen[ip] for ip in newest}
    v4 = _ordered(newest)
    v6 = [ip for ip in kept if ":" in ip][:max(0, MAX_IPS - len(v4))]
    domain.seen_ips = json.dumps(seen)
    domain.resolved_ips = json.dumps(v4 + v6)
    domain.dropped_ips = json.dumps(dropped)
    domain.resolved_at = now
    domain.last_error = None if (v4 or v6) else "Todas las direcciones de la respuesta se descartaron"
    domain.next_resolve_at = now + timedelta(seconds=bounded)
    return set(v4) != before_v4


def run_due(db: Session, now: datetime | None = None, resolver=None, budget: float = PASS_BUDGET,
            workers: int = WORKERS) -> int:
    """Resolve the exact domains that are due; reapply permissions if an applied (IPv4) set changed.

    Resolution runs in up to `workers` threads within `budget` seconds (what does not finish stays
    due). Each domain is stored and committed on its own: a domain deleted meanwhile is skipped and
    never undoes the others. Returns how many domains changed. Only the leader calls this.
    """
    now = now or _utcnow()
    resolver = resolver or resolve_name
    due = (db.query(IpGroupDomain)
           .filter(~IpGroupDomain.name.like("*.%"),
                   or_(IpGroupDomain.next_resolve_at.is_(None), IpGroupDomain.next_resolve_at <= now))
           .order_by(IpGroupDomain.next_resolve_at.is_(None).desc(), IpGroupDomain.next_resolve_at, IpGroupDomain.id)
           .limit(BATCH).all())
    if not due:
        return 0
    jobs = []
    for d in due:
        servers, via_rule = servers_for(db, d.ip_group.org_id, d.name)
        jobs.append((d.id, d.name, servers, via_rule or d.trust_public_private))
    guard = guard_for(db, resolver)
    db.rollback()  # release the read transaction while resolving (SQLite locks, long passes)

    results: dict[int, Answer | Exception] = {}
    deadline = time.monotonic() + budget

    def run(name, servers):
        try:
            return resolver(name, servers)
        except Exception as exc:  # noqa: BLE001 — recorded per domain
            return exc

    if workers <= 1:
        for did, name, servers, _ in jobs:
            if time.monotonic() > deadline:
                break
            results[did] = run(name, servers)
    else:
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="domains")
        futures = {pool.submit(run, name, servers): did for did, name, servers, _ in jobs}
        done, _ = wait(futures, timeout=max(0.0, deadline - time.monotonic()))
        for f in done:
            results[futures[f]] = f.result()
        pool.shutdown(wait=False, cancel_futures=True)

    changed = 0
    for did, name, _servers, private_ok in jobs:
        if did not in results:
            continue  # out of time: stays due
        try:
            domain = db.get(IpGroupDomain, did)
            if domain is None:
                continue
            domain.last_attempt_at = now
            outcome = results[did]
            if isinstance(outcome, Exception):
                moved = _store_failure(domain, outcome, now)
            else:
                moved = _store_success(domain, outcome, private_ok, guard, now)
            applied = domain.ipv4
            db.commit()
        except Exception:  # noqa: BLE001 — deleted meanwhile, or a write conflict: skip just this one
            db.rollback()
            logger.info("Domain %s changed while it was being resolved; skipped", name)
            continue
        if moved:
            changed += 1
            logger.info("Domain %s now applies %s", name, applied)
    if changed:
        from app.services import sync_service
        try:
            sync_service.apply_permission_changes(db)
        except Exception:  # noqa: BLE001 — saved; the next change or reconcile applies it
            logger.exception("Domain destinations changed but permissions could not be applied")
    return changed


# ── "Resolve now" ───────────────────────────────────────────────────────────

_last_manual: dict[int, float] = {}
_manual_lock = threading.Lock()


def reset_rate_limit() -> None:
    with _manual_lock:
        _last_manual.clear()


def request_resolution(db: Session, ip_group: IpGroup) -> int:
    """Mark the resource's exact domains as due and wake the loop (never resolves here).
    Raises TooSoon within MANUAL_COOLDOWN of the previous request for the same resource."""
    now = time.monotonic()
    with _manual_lock:
        last = _last_manual.get(ip_group.id)
        if last is not None and now - last < MANUAL_COOLDOWN:
            raise TooSoon()
        _last_manual[ip_group.id] = now
    queued = 0
    for domain in ip_group.domains:
        if not domain.wildcard:
            domain.next_resolve_at = None
            queued += 1
    db.commit()
    if queued:
        wake.set()
    return queued


def org_domain_count(db: Session, org_id: int) -> int:
    return (db.query(IpGroupDomain.id).join(IpGroup, IpGroup.id == IpGroupDomain.ip_group_id)
            .filter(IpGroup.org_id == org_id).count())
