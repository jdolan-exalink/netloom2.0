"""Builds the data behind the network map.

Everything here is derived from what NetLoom actually applies: online state from
WireGuard handshakes and reach from the same policy compiler that writes AllowedIPs.
"""
import ipaddress

from sqlalchemy.orm import Session, joinedload

from app.models.group import PeerGroup
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.schemas.topology import (
    Topology,
    TopologyDevice,
    TopologyGroup,
    TopologyMesh,
    TopologyMeshLink,
    TopologyNetwork,
    TopologyServer,
    TopologySite,
)
from app.services.membership import effective_groups
from app.services.policy_compiler import compile_access
from app.services.sync_service import sync_state
from app.services.wg_service import PeerStatus

_CONFIG = {"green": "applied", "yellow": "pending", "red": "pending"}


def _online(peer: Peer, statuses: dict[str, PeerStatus]) -> tuple[bool, int]:
    st = statuses.get(peer.public_key)
    if not st:
        return False, 0
    return bool(peer.is_enabled and st.is_online), int(st.last_handshake or 0)


def build_topology(db: Session, statuses: dict[str, PeerStatus], scope=None) -> Topology:
    from app.services.tenancy import scoped

    cfg = db.query(ServerConfig).first()
    server = TopologyServer(
        endpoint=cfg.endpoint if cfg else "",
        address=cfg.address if cfg else "",
        firewall_enabled=bool(cfg.firewall_enabled) if cfg else False,
    )

    networks = scoped(db.query(Network), Network, scope).order_by(Network.name).all()
    net_objs = [(n.id, ipaddress.ip_network(n.subnet, strict=False)) for n in networks]
    peers = scoped(db.query(Peer), Peer, scope).options(joinedload(Peer.user)).filter(Peer.revoked_at.is_(None)).order_by(Peer.name).all()
    memberships = effective_groups(db)

    def reached(cidrs: list[str]) -> list[int]:
        # The compiler may split a network into fragments (IP-group denies): any overlap counts.
        allowed = [ipaddress.ip_network(c, strict=False) for c in cidrs]
        return sorted({nid for nid, net in net_objs if any(a.version == net.version and a.overlaps(net) for a in allowed)})

    sites: list[TopologySite] = []
    devices: list[TopologyDevice] = []
    for p in peers:
        if getattr(p, "is_system", False) or p.peer_type == "server":
            continue
        online, hs = _online(p, statuses)
        if p.peer_type == "branch_office":
            sites.append(TopologySite(
                id=p.id, name=p.name, is_enabled=p.is_enabled, online=online, last_handshake=hs,
                network_ids=[n.id for n in networks if n.peer_id == p.id],
            ))
            continue
        reach = reached(compile_access(db, p.id).reachable)
        state, _ = sync_state(p)
        devices.append(TopologyDevice(
            id=p.id, name=p.name, owner=p.user.username if p.user else None, device_type=p.device_type,
            assigned_ip=p.assigned_ip, is_enabled=p.is_enabled, online=online, last_handshake=hs,
            config_state=_CONFIG.get(state, "pending"), group_ids=sorted(memberships.get(p.id, set())), reach=reach,
        ))

    groups: list[TopologyGroup] = []
    for g in scoped(db.query(PeerGroup), PeerGroup, scope).order_by(PeerGroup.name).all():
        members = [d for d in devices if g.id in d.group_ids]
        reach = sorted({n for d in members for n in d.reach})
        groups.append(TopologyGroup(id=g.id, name=g.name, device_ids=[d.id for d in members], reach=reach))

    return Topology(
        server=server,
        sites=sites,
        networks=[TopologyNetwork(id=n.id, name=n.name, subnet=n.subnet, site_id=n.peer_id) for n in networks],
        devices=devices,
        groups=groups,
        mesh=_mesh(cfg, {d.id for d in devices}),
    )


def _mesh(cfg, device_ids: set[int]) -> TopologyMesh:
    from app.services import mesh_service

    links = [TopologyMeshLink(a=a, b=b, state=s) for a, b, s in mesh_service.links() if a in device_ids and b in device_ids]
    return TopologyMesh(enabled=bool(cfg and getattr(cfg, "mesh_enabled", False)), links=links)
