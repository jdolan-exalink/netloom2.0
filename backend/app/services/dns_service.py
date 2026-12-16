"""Internal DNS: which names the hub answers and what DNS each device is told to use."""
from __future__ import annotations

import ipaddress
import json
import re
import time
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models.dns_record import DnsRecord
from app.models.peer import Peer
from app.models.server_config import ServerConfig

DEFAULT_DOMAIN = "netloom"
LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def slug(name: str) -> str:
    """Device name → DNS label: 'Lucía Laptop' → 'lucia-laptop'."""
    import unicodedata

    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:63].strip("-") or "device"


def valid_name(name: str) -> bool:
    return bool(name) and len(name) <= 200 and all(LABEL.match(part) for part in name.split("."))


def domain_of(cfg: ServerConfig | None) -> str:
    return ((cfg.vpn_domain if cfg else None) or DEFAULT_DOMAIN).strip(".").lower()


def hub_ip(cfg: ServerConfig) -> str:
    return str(ipaddress.ip_interface(cfg.address).ip)


def dns_for(peer: Peer, cfg: ServerConfig | None) -> str | None:
    """The DNS line a device gets: its own override, else the hub (with the search domain), else the server's."""
    if peer.dns:
        return peer.dns
    if cfg and cfg.dns_enabled:
        return f"{hub_ip(cfg)}, {domain_of(cfg)}"
    return cfg.dns if cfg else None


@dataclass(frozen=True)
class Forward:
    """Split DNS rule as the listener sees it: who (tunnel IPs; None = everyone) asks where."""
    domain: str
    servers: tuple[str, ...]
    peer_ips: frozenset[str] | None = None


@dataclass(frozen=True)
class Zone:
    domain: str
    names: dict[str, list[str]]  # fqdn (no trailing dot) → addresses
    forwards: tuple[Forward, ...] = ()


def forward_for(zone: Zone, name: str, src_ip: str) -> list[str] | None:
    """The servers of the longest rule that matches `name` and applies to `src_ip`; None = none."""
    best: Forward | None = None
    for f in zone.forwards:
        if (name == f.domain or name.endswith("." + f.domain)) and (f.peer_ips is None or src_ip in f.peer_ips):
            if best is None or len(f.domain) > len(best.domain):
                best = f
    return list(best.servers) if best else None


def hub_addresses(db: Session) -> set[str]:
    """Every address the hub's DNS listens on (wg0 and the extra overlays)."""
    from app.models.overlay import Overlay

    cfg = db.query(ServerConfig).first()
    out = {hub_ip(cfg)} if cfg else set()
    out.update(str(ipaddress.ip_interface(o.address).ip) for o in db.query(Overlay).all())
    return out


def forward_server_problem(db: Session, server: str) -> str | None:
    """Why `server` cannot be a split DNS server: the hub itself (loop) or not routable."""
    ip = ipaddress.ip_address(server)
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return f"«{server}» no es una dirección a la que el hub pueda reenviar"
    if server in hub_addresses(db):
        return f"«{server}» es el propio DNS del hub"
    return None


_UNSET = object()


def routes_for(db: Session, peer: Peer, access=_UNSET) -> list[dict]:
    """The split DNS rules that apply to this device (its organization, enabled, and one of its
    groups or no groups), plus its domain destinations, for GET /api/v1/client/config.
    `access`: policy_compiler.domain_access(db, peer) when the caller already has it."""
    from app.models.dns_forward import DnsForward
    from app.models.organization import DEFAULT_ORG_ID

    rules = db.query(DnsForward).filter(DnsForward.org_id == peer.org_id, DnsForward.enabled == True)  # noqa: E712
    rules = rules.order_by(DnsForward.domain).all()
    mine = _groups_of(db, peer) if any(json.loads(r.group_ids or "[]") for r in rules) else set()
    applying = [r for r in rules if _applies(r, mine)]
    out: list[dict] = []
    if peer.overlay_id is not None or peer.org_id == DEFAULT_ORG_ID:
        # wg0 applies the Default organization's forwarding rules only.
        out = [{"domain": r.domain, "servers": [s for s in r.servers.split(",") if s]} for r in applying]
    return out + _domain_routes(db, peer, out, applying, access)


def _groups_of(db: Session, peer: Peer) -> set[int]:
    from app.services.membership import effective_groups
    return effective_groups(db).get(peer.id, set())


def _applies(rule, groups: set[int]) -> bool:
    wanted = set(json.loads(rule.group_ids or "[]"))
    return not wanted or bool(groups & wanted)


def _covers(parent: str, name: str) -> bool:
    return name == parent or name.endswith("." + parent)


def _domain_routes(db: Session, peer: Peer, listed: list[dict], applying: list, access) -> list[dict]:
    """Domain destinations of the resources this device may reach, resolved over the tunnel
    (docs/DESTINOS-DOMINIO.md). The same choice the hub's resolution job makes: the organization's
    forwarding rule that covers the name (when it applies to this device), else the hub's DNS.
    A route already listed that covers the name (suffix match) is enough. `*.empresa.local`
    routes `empresa.local` (a route covers the domain and everything below it). Only while the
    internal DNS is on: otherwise nothing listens on the hub."""
    from app.services.policy_compiler import domain_access

    cfg = db.query(ServerConfig).first()
    if not cfg or not cfg.dns_enabled:
        return []
    if access is _UNSET:
        access = domain_access(db, peer)
    if access is None or not access.domains:
        return []
    hub = hub_ip(cfg)
    if peer.overlay_id is not None:
        from app.models.overlay import Overlay
        overlay = db.get(Overlay, peer.overlay_id)
        if overlay is not None:
            hub = str(ipaddress.ip_interface(overlay.address).ip)  # the hub on its own VPN network
    mine = hub_addresses(db)
    out = []
    for name in sorted({d[2:] if d.startswith("*.") else d for d in access.domains}):
        if any(_covers(r["domain"], name) for r in listed):
            continue
        rule = max((r for r in applying if _covers(r.domain, name)), key=lambda r: len(r.domain), default=None)
        servers = [s.strip() for s in rule.servers.split(",") if s.strip() and s.strip() not in mine] if rule else []
        out.append({"domain": name, "servers": servers or [hub]})
    return out


def build_forwards(db: Session, org_id: int, overlay_id: int | None = None) -> tuple[Forward, ...]:
    """The organization's active rules, with the tunnel IPs of their groups' devices on this
    listener (wg0: overlay_id None; an extra overlay: its own devices)."""
    import json

    from app.models.dns_forward import DnsForward
    from app.services.membership import effective_groups

    rules = db.query(DnsForward).filter(DnsForward.org_id == org_id, DnsForward.enabled == True)  # noqa: E712
    rules = rules.order_by(DnsForward.domain).all()
    if not rules:
        return ()
    groups = effective_groups(db) if any(json.loads(r.group_ids or "[]") for r in rules) else {}
    peers = db.query(Peer.id, Peer.assigned_ip).filter(
        Peer.org_id == org_id, Peer.revoked_at.is_(None), Peer.is_enabled == True,  # noqa: E712
        Peer.overlay_id.is_(None) if overlay_id is None else Peer.overlay_id == overlay_id).all()
    out = []
    for r in rules:
        wanted = set(json.loads(r.group_ids or "[]"))
        # No groups = the organization's devices on this listener; never "anyone who asks": wg0 is
        # shared with other organizations' devices (docs/MULTITENANT.md).
        ips = frozenset(str(ipaddress.ip_interface(ip).ip) for pid, ip in peers
                        if not wanted or groups.get(pid, set()) & wanted)
        out.append(Forward(r.domain, tuple(s for s in r.servers.split(",") if s), ips))
    return tuple(out)


def build_zone(db: Session, org_id: int | None = None) -> Zone:
    """The names the hub answers. Multitenancy: only the Default organization's devices and
    records are published (the hub DNS cannot tell which organization asks; docs/MULTITENANT.md)."""
    from app.models.organization import DEFAULT_ORG_ID

    org_id = DEFAULT_ORG_ID if org_id is None else org_id
    cfg = db.query(ServerConfig).first()
    domain = domain_of(cfg)
    names: dict[str, list[str]] = {}
    if cfg:
        names[f"hub.{domain}"] = [hub_ip(cfg)]
    # Only the default overlay: the hub DNS listens on its address, and names of
    # extra overlays must not leak to it (see docs/MULTI-NETWORK.md).
    peers = db.query(Peer).filter(Peer.is_enabled == True, Peer.revoked_at.is_(None), Peer.peer_type != "server",  # noqa: E712
                                  Peer.overlay_id.is_(None), Peer.org_id == org_id).all()
    for p in sorted(peers, key=lambda p: p.id):
        fqdn = f"{slug(p.name)}.{domain}"
        names.setdefault(fqdn, [str(ipaddress.ip_interface(p.assigned_ip).ip)])  # first one wins on a clash
    for r in db.query(DnsRecord).filter(DnsRecord.org_id == org_id).order_by(DnsRecord.id).all():
        names.setdefault(f"{r.name}.{domain}", []).append(r.address)  # custom names may add addresses
    return Zone(domain, names, build_forwards(db, org_id))


def build_overlay_zone(db: Session, overlay_id: int) -> Zone:
    """The names the hub answers on an extra overlay's address (wg1, wg2, ...).

    Only the overlay's own peers and its organization's custom records: the listener sits on
    the overlay's hub address, so every client asking there is in that overlay. Names of wg0,
    of other overlays and of other organizations never show up here.
    """
    from app.models.overlay import Overlay

    cfg = db.query(ServerConfig).first()
    domain = domain_of(cfg)
    overlay = db.get(Overlay, overlay_id)
    if overlay is None:
        return Zone(domain, {})
    names: dict[str, list[str]] = {f"hub.{domain}": [str(ipaddress.ip_interface(overlay.address).ip)]}
    peers = db.query(Peer).filter(Peer.is_enabled == True, Peer.revoked_at.is_(None), Peer.peer_type != "server",  # noqa: E712
                                  Peer.overlay_id == overlay.id, Peer.org_id == overlay.org_id).all()
    for p in sorted(peers, key=lambda p: p.id):
        fqdn = f"{slug(p.name)}.{domain}"
        names.setdefault(fqdn, [str(ipaddress.ip_interface(p.assigned_ip).ip)])
    for r in db.query(DnsRecord).filter(DnsRecord.org_id == overlay.org_id).order_by(DnsRecord.id).all():
        names.setdefault(f"{r.name}.{domain}", []).append(r.address)
    return Zone(domain, names, build_forwards(db, overlay.org_id, overlay.id))


def org_zones(db: Session, org_id: int) -> list[Zone]:
    """Every zone that publishes names of this organization: wg0 for Default, plus its overlays."""
    from app.models.organization import DEFAULT_ORG_ID
    from app.models.overlay import Overlay

    zones = [build_zone(db)] if org_id == DEFAULT_ORG_ID else []
    for ov in db.query(Overlay).filter(Overlay.org_id == org_id).order_by(Overlay.id).all():
        zones.append(build_overlay_zone(db, ov.id))
    return zones


class ZoneCache:
    """Rebuilt at most every `ttl` seconds; the DNS thread never holds a DB session for long.

    `build` defaults to the wg0 zone; overlay listeners pass their own builder.
    """

    def __init__(self, session_factory, ttl: float = 10.0, build=None) -> None:
        self.session_factory, self.ttl = session_factory, ttl
        self.build = build or build_zone
        self._zone: Zone | None = None
        self._at = 0.0

    def get(self) -> Zone:
        now = time.monotonic()
        if self._zone is None or now - self._at > self.ttl:
            db = self.session_factory()
            try:
                self._zone = self.build(db)
            finally:
                db.close()
            self._at = now
        return self._zone
