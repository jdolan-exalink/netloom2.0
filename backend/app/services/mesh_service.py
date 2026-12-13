"""Mesh MVP: coordinates direct WireGuard links between devices.

The server never carries mesh traffic: it only tells each device which other devices it
may connect to directly and on which endpoints. A pair is offered only if the hub
firewall would let traffic through in both directions (or the firewall is off), so the
mesh can never open something the hub keeps closed. If a direct link does not come up,
the agent removes it and traffic keeps flowing through the hub (see docs/.../mesh-design).
"""
from __future__ import annotations

import ipaddress
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services.policy_compiler import compile_access
from app.services.wg_service import PeerStatus

CANDIDATE_TTL = timedelta(minutes=5)
LINK_TTL = timedelta(minutes=2)
KEEPALIVE = 5


@dataclass
class MeshPeer:
    peer_id: int
    name: str
    public_key: str
    tunnel_ip: str
    endpoints: list[str] = field(default_factory=list)
    persistent_keepalive: int = KEEPALIVE


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ip(peer: Peer) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    return ipaddress.ip_interface(peer.assigned_ip).ip


def mesh_enabled(db: Session) -> bool:
    cfg = db.query(ServerConfig).first()
    return bool(cfg and cfg.mesh_enabled)


def _firewall_enabled(db: Session) -> bool:
    cfg = db.query(ServerConfig).first()
    return bool(cfg and cfg.firewall_enabled)


def report_candidates(db: Session, peer: Peer, listen_port: int, local_endpoints: list[str], now: datetime | None = None) -> None:
    clean = []
    for ep in local_endpoints[:8]:
        host, _, port = ep.rpartition(":")
        try:
            ipaddress.ip_address(host.strip("[]"))
            if 1 <= int(port) <= 65535:
                clean.append(ep)
        except ValueError:
            continue
    peer.mesh_listen_port = listen_port
    peer.mesh_local_endpoints = json.dumps(clean)
    peer.mesh_reported_at = now or datetime.now(timezone.utc)
    db.commit()


def _reaches(db: Session, src: Peer, dst: Peer, cache: dict[int, list]) -> bool:
    if src.id not in cache:
        # Only destinations open on every port: a direct link skips the hub's
        # firewall, so port-limited access must keep going through the hub.
        cache[src.id] = [ipaddress.ip_network(c, strict=False) for c in compile_access(db, src.id).full]
    target = _ip(dst)
    return any(target in net for net in cache[src.id])


def peers_for(db: Session, me: Peer, statuses: dict[str, PeerStatus], now: datetime | None = None) -> list[MeshPeer]:
    now = now or datetime.now(timezone.utc)
    if not mesh_enabled(db) or not me.is_enabled:
        return []
    firewall = _firewall_enabled(db)
    cache: dict[int, list] = {}
    out: list[MeshPeer] = []
    others = (
        db.query(Peer)
        .filter(Peer.id != me.id, Peer.is_enabled == True, Peer.revoked_at.is_(None), Peer.peer_type != "server")  # noqa: E712
        .all()
    )
    for other in others:
        if getattr(other, "is_system", False) or other.peer_type == "branch_office":
            continue
        reported = _utc(other.mesh_reported_at)
        if reported is None or now - reported > CANDIDATE_TTL:
            continue
        if firewall and not (_reaches(db, me, other, cache) and _reaches(db, other, me, cache)):
            continue
        endpoints: list[str] = []
        st = statuses.get(other.public_key)
        if st and st.endpoint:
            endpoints.append(st.endpoint)
        for ep in json.loads(other.mesh_local_endpoints or "[]"):
            if ep not in endpoints:
                endpoints.append(ep)
        if not endpoints:
            continue
        out.append(MeshPeer(peer_id=other.id, name=other.name, public_key=other.public_key,
                            tunnel_ip=str(_ip(other)), endpoints=endpoints))
    return sorted(out, key=lambda p: p.name)


# Link status reported by agents (in memory: it is live state, not configuration).
_links: dict[tuple[int, int], tuple[str, datetime]] = {}
_links_lock = threading.Lock()


def record_status(peer_id: int, direct: list[int], relayed: list[int], now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    with _links_lock:
        for other, state in [(o, "direct") for o in direct] + [(o, "relayed") for o in relayed]:
            a, b = sorted((peer_id, other))
            prev = _links.get((a, b))
            # "direct" from either side wins over "relayed" reported at the same time.
            if prev and prev[0] == "direct" and state == "relayed" and now - prev[1] < timedelta(seconds=30):
                continue
            _links[(a, b)] = (state, now)


def links(now: datetime | None = None) -> list[tuple[int, int, str]]:
    now = now or datetime.now(timezone.utc)
    with _links_lock:
        for k in [k for k, (_, t) in _links.items() if now - t > LINK_TTL]:
            del _links[k]
        return sorted((a, b, s) for (a, b), (s, _) in _links.items())
