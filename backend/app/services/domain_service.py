"""Domain destinations of resources: resolution by the leader (docs/DESTINOS-DOMINIO.md).

Exact names are resolved here, in the background loop `watch_domains` (app.main), and only on
the leader. Request handlers and the policy compiler never resolve: handlers mark a domain as
due and wake the loop; the compiler reads `IpGroupDomain.resolved_ips`.

A minimal DNS client (no extra dependency) asks for A and AAAA with the hub's resolvers, the
same ones its internal DNS forwards to, or the servers of the organization's split DNS rule
that covers the name. It reads the answers' TTL, bounded to [MIN_TTL, MAX_TTL].
"""
from __future__ import annotations

import ipaddress
import json
import logging
import secrets
import struct
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.ip_group import IpGroup, IpGroupDomain

logger = logging.getLogger(__name__)

A, AAAA, CNAME = 1, 28, 5
MIN_TTL = 60
MAX_TTL = 3600
DEFAULT_TTL = 300
RETRY_AFTER_FAILURE = 60  # seconds
KEEP_LAST_GOOD = timedelta(hours=24)
MAX_IPS = 32
BATCH = 200  # domains per pass, so one pass never runs for minutes
MANUAL_COOLDOWN = 30.0  # seconds between two "resolve now" of the same resource
QUERY_TIMEOUT = 2.0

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


# ── DNS client ──────────────────────────────────────────────────────────────

def build_query(name: str, qtype: int, qid: int | None = None) -> bytes:
    """A standard recursive query for one name (ASCII, already IDNA-encoded)."""
    qid = secrets.randbits(16) if qid is None else qid
    header = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.strip(".").split(".")) + b"\0"
    return header + qname + struct.pack("!HH", qtype, 1)


def _skip_name(msg: bytes, i: int) -> int:
    """Offset right after a (possibly compressed) name starting at i."""
    while True:
        if i >= len(msg):
            raise ResolveError("Respuesta DNS inválida")
        n = msg[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        if n & 0xC0:
            raise ResolveError("Respuesta DNS inválida")
        i += 1 + n


def parse_reply(msg: bytes, qid: int) -> tuple[int, list[tuple[str, int]]]:
    """(rcode, [(address, ttl)]) of the A/AAAA records in the answer section of a reply.

    Records of other types (a CNAME chain) are skipped: a recursive resolver already followed it.
    """
    if len(msg) < 12:
        raise ResolveError("Respuesta DNS inválida")
    rid, flags, qd, an = struct.unpack("!HHHH", msg[:8])
    if rid != qid or not flags & 0x8000:
        raise ResolveError("Respuesta DNS que no corresponde a la consulta")
    rcode = flags & 0x000F
    i = 12
    for _ in range(qd):
        i = _skip_name(msg, i) + 4
    records: list[tuple[str, int]] = []
    for _ in range(an):
        i = _skip_name(msg, i)
        if i + 10 > len(msg):
            raise ResolveError("Respuesta DNS inválida")
        rtype, _rclass, ttl, rdlen = struct.unpack("!HHIH", msg[i:i + 10])
        i += 10
        rdata = msg[i:i + rdlen]
        i += rdlen
        if rtype == A and rdlen == 4:
            records.append((str(ipaddress.IPv4Address(rdata)), ttl))
        elif rtype == AAAA and rdlen == 16:
            records.append((str(ipaddress.IPv6Address(rdata)), ttl))
    return rcode, records


def _forward(msg: bytes, servers: list[str], timeout: float = QUERY_TIMEOUT) -> bytes:
    from app import dns
    return dns.forward(msg, servers, timeout=timeout)


_RCODES = {2: "SERVFAIL: el DNS no pudo resolverlo", 3: "NXDOMAIN: el nombre no existe", 5: "REFUSED: el DNS rechazó la consulta"}


def resolve_name(name: str, servers: list[str]) -> Answer:
    """A and AAAA of `name`; the smallest TTL of the records. Raises ResolveError."""
    ips: set[str] = set()
    ttls: list[int] = []
    errors: list[str] = []
    for qtype in (A, AAAA):
        qid = secrets.randbits(16)
        rcode, records = parse_reply(_forward(build_query(name, qtype, qid), servers), qid)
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
    return Answer(_ordered(ips), min(ttls) if ttls else None)


def _ordered(ips) -> list[str]:
    """IPv4 first, each family in numeric order."""
    return [str(a) for a in sorted({ipaddress.ip_address(i) for i in ips}, key=lambda a: (a.version, a))]


# ── Which servers ───────────────────────────────────────────────────────────

def servers_for(db: Session, org_id: int, name: str) -> list[str]:
    """The split DNS rule of the organization that covers the name (longest wins), else the hub's
    upstream resolvers (as its internal DNS forwards), never the hub's own listeners."""
    from app import dns
    from app.models.dns_forward import DnsForward
    from app.models.server_config import ServerConfig
    from app.services.dns_service import hub_addresses

    best = None
    for rule in db.query(DnsForward).filter(DnsForward.org_id == org_id, DnsForward.enabled == True).all():  # noqa: E712
        if (name == rule.domain or name.endswith("." + rule.domain)) and (best is None or len(rule.domain) > len(best.domain)):
            best = rule
    mine = hub_addresses(db)
    if best is not None:
        servers = [s.strip() for s in best.servers.split(",") if s.strip() and s.strip() not in mine]
        if servers:
            return servers
    cfg = db.query(ServerConfig).first()
    configured = [s.strip() for s in ((cfg.dns_upstream if cfg else "") or "").split(",") if s.strip()]
    return [s for s in configured or dns.system_upstreams() if s not in mine] or ["1.1.1.1"]


# ── The job ─────────────────────────────────────────────────────────────────

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the DateTime columns


def _bounded(ttl: int | None) -> int:
    if ttl is None:
        return DEFAULT_TTL
    return max(MIN_TTL, min(MAX_TTL, int(ttl)))


def _resolve_one(db: Session, domain: IpGroupDomain, now: datetime, resolver) -> bool:
    """Resolve one exact domain and store the outcome. True when its address set changed."""
    before = domain.ips
    domain.last_attempt_at = now
    try:
        answer = resolver(domain.name, servers_for(db, domain.ip_group.org_id, domain.name))
        ips = _ordered(answer.ips)[:MAX_IPS]
        if not ips:
            raise ResolveError("El nombre no tiene direcciones (A ni AAAA)")
    except Exception as exc:  # noqa: BLE001 — any failure is recorded, never raised to the loop
        domain.last_error = (str(exc) or exc.__class__.__name__)[:300]
        domain.next_resolve_at = now + timedelta(seconds=RETRY_AFTER_FAILURE)
        if before and (domain.resolved_at is None or now - domain.resolved_at > KEEP_LAST_GOOD):
            domain.resolved_ips = "[]"  # the last good answer is too old to keep trusting it
            logger.warning("Domain %s: no answer for 24 h, its addresses are dropped (%s)", domain.name, exc)
            return True
        return False
    domain.resolved_ips = json.dumps(ips)
    domain.resolved_at = now
    domain.last_error = None
    domain.next_resolve_at = now + timedelta(seconds=_bounded(answer.ttl))
    return ips != before


def run_due(db: Session, now: datetime | None = None, resolver=None) -> int:
    """Resolve every exact domain that is due; reapply permissions if any address set changed.
    Returns how many domains changed. Only the leader calls this (app.main.watch_domains)."""
    now = now or _utcnow()
    resolver = resolver or resolve_name
    due = (db.query(IpGroupDomain)
           .filter(~IpGroupDomain.name.like("*.%"),
                   or_(IpGroupDomain.next_resolve_at.is_(None), IpGroupDomain.next_resolve_at <= now))
           .order_by(IpGroupDomain.next_resolve_at.is_(None).desc(), IpGroupDomain.next_resolve_at, IpGroupDomain.id)
           .limit(BATCH).all())
    changed = 0
    for domain in due:
        if _resolve_one(db, domain, now, resolver):
            changed += 1
            logger.info("Domain %s now resolves to %s", domain.name, domain.ips)
    db.commit()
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
