"""Internal DNS: which names the hub answers and what DNS each device is told to use."""
from __future__ import annotations

import ipaddress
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
class Zone:
    domain: str
    names: dict[str, list[str]]  # fqdn (no trailing dot) → addresses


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
    return Zone(domain, names)


class ZoneCache:
    """Rebuilt at most every `ttl` seconds; the DNS thread never holds a DB session for long."""

    def __init__(self, session_factory, ttl: float = 10.0) -> None:
        self.session_factory, self.ttl = session_factory, ttl
        self._zone: Zone | None = None
        self._at = 0.0

    def get(self) -> Zone:
        now = time.monotonic()
        if self._zone is None or now - self._at > self.ttl:
            db = self.session_factory()
            try:
                self._zone = build_zone(db)
            finally:
                db.close()
            self._at = now
        return self._zone
