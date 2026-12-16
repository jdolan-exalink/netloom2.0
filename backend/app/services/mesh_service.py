"""Mesh MVP: coordinates direct WireGuard links between devices.

The server never carries mesh traffic: it only tells each device which other devices it
may connect to directly and on which endpoints, plus what each of them may open on it
(`inbound`). With the hub firewall on, a pair is offered if:
  - both agents enforce `inbound` locally (nftables) and either side may reach the other
    on at least one port; the receiving agent drops everything else, or
  - (older agents) both may reach each other on every port, as before.
So the mesh can never open something the hub keeps closed. If a direct link does not come up,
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
    inbound: dict = field(default_factory=lambda: {"all": True, "rules": []})
    preshared_key: str | None = None  # both ends declared "psk" (docs/POST-QUANTUM.md)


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


def report_candidates(db: Session, peer: Peer, listen_port: int, local_endpoints: list[str],
                      now: datetime | None = None, firewall: bool = False, nat_type: str = "unknown") -> None:
    clean = []
    for ep in local_endpoints[:8]:
        host, _, port = ep.rpartition(":")
        try:
            ipaddress.ip_address(host.strip("[]"))
            if 1 <= int(port) <= 65535:
                clean.append(ep)
        except ValueError:
            continue
    now = now or datetime.now(timezone.utc)
    before = (peer.mesh_listen_port, bool(peer.mesh_firewall), peer.mesh_nat, peer.mesh_local_endpoints)
    previous = _utc(peer.mesh_reported_at)
    peer.mesh_listen_port = listen_port
    peer.mesh_firewall = bool(firewall)
    peer.mesh_nat = nat_type
    peer.mesh_local_endpoints = json.dumps(clean)
    peer.mesh_reported_at = now
    after = (peer.mesh_listen_port, peer.mesh_firewall, peer.mesh_nat, peer.mesh_local_endpoints)
    changed = before != after or previous is None or now - previous > CANDIDATE_TTL
    db.commit()
    if changed:
        # After the commit, in its own transaction: a failed hint never undoes the report.
        _notify_mesh_change(db, peer)


def _notify_mesh_change(db: Session, peer: Peer) -> None:
    """Tell the devices that may link to ``peer`` that its candidates changed (real-time hint)."""
    from app.services import client_events
    try:
        if not mesh_enabled(db) or not peer.is_enabled or peer.revoked_at is not None:
            return
        if getattr(peer, "is_system", False) or peer.peer_type in ("server", "branch_office"):
            return  # never offered as a mesh peer
        firewall = _firewall_enabled(db)
        cache: dict[int, list] = {}
        others = (
            db.query(Peer)
            .filter(Peer.id != peer.id, Peer.is_enabled == True, Peer.revoked_at.is_(None),  # noqa: E712
                    Peer.peer_type != "server", Peer.user_id.isnot(None), Peer.org_id == peer.org_id,
                    Peer.overlay_id == peer.overlay_id)
            .all()
        )
        for other in others:
            if _pair_inbound(db, other, peer, firewall, cache) is not None:
                client_events.emit(db, client_events.MESH_CHANGED, other.user_id, other.id)
        db.commit()
    except Exception:  # noqa: BLE001  (a hint: never fail the candidates report)
        db.rollback()
        import logging
        logging.getLogger(__name__).warning("Mesh: could not notify candidate change", exc_info=True)


def _rules(db: Session, src: Peer, cache: dict[int, object]):
    if src.id not in cache:
        acc = compile_access(db, src.id)
        cache[src.id] = ([ipaddress.ip_network(c, strict=False) for c in acc.full], list(acc.port_allow))
    return cache[src.id]


def inbound(db: Session, src: Peer, dst: Peer, cache: dict) -> dict:
    """What `src` may open on `dst`: everything, some ports, or nothing (all=False, no rules)."""
    full, ports = _rules(db, src, cache)
    target = _ip(dst)
    if any(target in net for net in full):
        return {"all": True, "rules": []}
    rules = sorted(
        {(r.protocol, r.port_start, r.port_end) for r in ports if r.matches(str(target))}
    )
    return {"all": False, "rules": [{"protocol": p, "port_start": a, "port_end": b} for p, a, b in rules]}


def nat_allows(a: str | None, b: str | None) -> bool:
    """Skip pairs that cannot punch through: a side without UDP, or two symmetric NATs."""
    if "blocked" in (a, b):
        return False
    return not (a == "symmetric" and b == "symmetric")


def _is_loopback(endpoint: str) -> bool:
    host = endpoint.rpartition(":")[0].strip("[]")
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _some(rule: dict) -> bool:
    return rule["all"] or bool(rule["rules"])


def _pair_inbound(db: Session, me: Peer, other: Peer, firewall: bool, cache: dict) -> dict | None:
    """What ``other`` may open on ``me`` over a direct link, or None if the pair is not offered
    (policy and NAT only: candidate freshness and endpoints are checked by the caller)."""
    if firewall:
        to_other, to_me = inbound(db, me, other, cache), inbound(db, other, me, cache)
        if me.mesh_firewall and other.mesh_firewall:
            # Each side drops what the other may not open; an empty direction is fine.
            if not (_some(to_other) or _some(to_me)):
                return None
        elif not (to_other["all"] and to_me["all"]):
            # Without a local firewall a direct link would skip the hub's port rules.
            return None
        allowed_in = to_me
    else:
        allowed_in = {"all": True, "rules": []}
    if not nat_allows(me.mesh_nat, other.mesh_nat):
        return None
    return allowed_in


def pair_psk(key_a: str, key_b: str) -> str:
    """The WireGuard preshared key of a direct link: the same for both ends, nothing stored.

    Derived from the server secret and both public keys, so it changes when either key rotates.
    """
    import base64
    import hashlib
    import hmac

    from app.config import settings
    subkey = hmac.new(settings.secret_key.encode(), b"netloom/mesh-psk/v1", hashlib.sha256).digest()
    msg = "|".join(sorted((key_a, key_b)))
    return base64.b64encode(hmac.new(subkey, msg.encode(), hashlib.sha256).digest()).decode()


def peers_for(db: Session, me: Peer, statuses: dict[str, PeerStatus], now: datetime | None = None) -> list[MeshPeer]:
    now = now or datetime.now(timezone.utc)
    if not mesh_enabled(db) or not me.is_enabled:
        return []
    from app.models.server_config import ServerConfig
    from app.services import posture_service
    from app.services import session_expiry_service
    cfg = db.query(ServerConfig).first()
    if posture_service.quarantined(cfg, me):
        return []  # device posture quarantine: everything through the hub's firewall
    if session_expiry_service.expired(cfg, me):
        return []  # session expired: no access at all
    firewall = _firewall_enabled(db)
    cache: dict[int, list] = {}
    out: list[MeshPeer] = []
    others = (
        db.query(Peer)
        .filter(Peer.id != me.id, Peer.is_enabled == True, Peer.revoked_at.is_(None), Peer.peer_type != "server",  # noqa: E712
                Peer.org_id == me.org_id)  # multitenancy: never pair devices of two organizations
        .all()
    )
    for other in others:
        if getattr(other, "is_system", False) or other.peer_type == "branch_office":
            continue
        if posture_service.quarantined(cfg, other):
            continue
        if session_expiry_service.expired(cfg, other):
            continue
        if other.overlay_id != me.overlay_id:
            continue  # multi-network: direct links only inside one overlay
        if other.org_id != me.org_id:
            continue  # multitenancy (also checked in the query): firewall on or off
        reported = _utc(other.mesh_reported_at)
        if reported is None or now - reported > CANDIDATE_TTL:
            continue
        allowed_in = _pair_inbound(db, me, other, firewall, cache)
        if allowed_in is None:
            continue
        endpoints: list[str] = []
        st = statuses.get(other.public_key)
        if st and st.endpoint and not _is_loopback(st.endpoint):  # relayed peers show 127.0.0.1
            endpoints.append(st.endpoint)
        for ep in json.loads(other.mesh_local_endpoints or "[]"):
            if ep not in endpoints:
                endpoints.append(ep)
        if not endpoints:
            continue
        psk = pair_psk(me.public_key, other.public_key) if me.psk_capable and other.psk_capable else None
        out.append(MeshPeer(peer_id=other.id, name=other.name, public_key=other.public_key,
                            tunnel_ip=str(_ip(other)), endpoints=endpoints, inbound=allowed_in, preshared_key=psk))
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
