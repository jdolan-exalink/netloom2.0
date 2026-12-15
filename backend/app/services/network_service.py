import json
import ipaddress

from sqlalchemy.orm import Session
from fastapi import HTTPException

from app.models.group import GroupNetworkAccess
from app.models.network import Network
from app.models.peer import Peer, PeerNetworkAccess
from app.schemas.network import NetworkCreate, NetworkUpdate
from app.services.membership import ensure_all_group
from app.utils.ip_utils import subnets_overlap


def list_networks(db: Session, scope=None) -> list[Network]:
    from app.services.tenancy import scoped

    return scoped(db.query(Network), Network, scope).order_by(Network.name).all()


def get_network(db: Session, network_id: int, scope=None) -> Network | None:
    from app.services.tenancy import scoped

    return scoped(db.query(Network), Network, scope).filter(Network.id == network_id).first()


def get_network_with_peers(db: Session, network_id: int) -> dict:
    network = get_network(db, network_id)
    if not network:
        return {}

    access_rows = db.query(PeerNetworkAccess).filter(
        PeerNetworkAccess.network_id == network_id
    ).all()
    peer_ids = [a.peer_id for a in access_rows]
    peers = db.query(Peer).filter(Peer.id.in_(peer_ids)).all() if peer_ids else []
    peer_info = [
        {
            "id": p.id,
            "name": p.name,
            "peer_type": p.peer_type,
            "assigned_ip": p.assigned_ip,
            "device_type": p.device_type,
        }
        for p in peers
    ]

    return {
        "id": network.id,
        "name": network.name,
        "subnet": network.subnet,
        "description": network.description,
        "network_type": network.network_type,
        "is_default": network.is_default,
        "nat_enabled": network.nat_enabled,
            "gateway_ip": network.gateway_ip,
        "peer_id": network.peer_id,
        "backup_peer_id": network.backup_peer_id,
        "failover_from_peer_id": network.failover_from_peer_id,
        "failover_at": network.failover_at,
        "peer_count": len(peers),
        "peers": peer_info,
    }


def list_networks_with_peers(db: Session, scope=None) -> list[dict]:
    networks = list_networks(db, scope)
    result = []
    for network in networks:
        access_rows = db.query(PeerNetworkAccess).filter(
            PeerNetworkAccess.network_id == network.id
        ).all()
        peer_ids = [a.peer_id for a in access_rows]
        peers = db.query(Peer).filter(Peer.id.in_(peer_ids)).all() if peer_ids else []
        peer_info = [
            {
                "id": p.id,
                "name": p.name,
                "peer_type": p.peer_type,
                "assigned_ip": p.assigned_ip,
                "device_type": p.device_type,
            }
            for p in peers
        ]
        result.append({
            "id": network.id,
            "name": network.name,
            "subnet": network.subnet,
            "description": network.description,
            "network_type": network.network_type,
            "is_default": network.is_default,
            "nat_enabled": network.nat_enabled,
            "gateway_ip": network.gateway_ip,
            "peer_id": network.peer_id,
            "backup_peer_id": network.backup_peer_id,
            "failover_from_peer_id": network.failover_from_peer_id,
            "failover_at": network.failover_at,
            "peer_count": len(peers),
            "peers": peer_info,
            "org_id": network.org_id,
        })
    return result


def _validate_gateway(db, peer_id, gateway_ip, org_id=None):
    if peer_id is not None and gateway_ip:
        raise HTTPException(422, "Elegí un peer gateway o una IP de siguiente salto")
    if peer_id is not None:
        peer = db.get(Peer, peer_id)
        # The VPN server peer is shared infrastructure; sites must be of the network's organization.
        if peer is not None and org_id is not None and peer.peer_type != "server" and peer.org_id != org_id:
            peer = None
        if not peer or peer.peer_type not in {"branch_office", "server"}:
            raise HTTPException(422, "El gateway debe ser una sucursal o el servidor VPN")


def _validate_backup(db, network: Network, backup_peer_id) -> None:
    """Route failover: the backup is another site (branch office) of the network's organization,
    on the same VPN network as the primary, and only when the gateway is a site."""
    if backup_peer_id is None:
        return
    primary = db.get(Peer, network.failover_from_peer_id or network.peer_id) if (
        network.failover_from_peer_id or network.peer_id) else None
    if primary is None or primary.peer_type != "branch_office" or network.gateway_ip:
        raise HTTPException(422, "El sitio de respaldo solo se usa cuando el gateway de la red es un sitio")
    peer = db.get(Peer, backup_peer_id)
    if (not peer or peer.peer_type != "branch_office" or peer.org_id != network.org_id
            or backup_peer_id in {network.peer_id, network.failover_from_peer_id}):
        raise HTTPException(422, "El sitio de respaldo tiene que ser otro sitio de la organización")
    if peer.overlay_id != primary.overlay_id:
        raise HTTPException(422, "El sitio de respaldo tiene que estar en la misma red VPN que el principal")


def end_failover(network: Network) -> None:
    network.failover_from_peer_id = network.failover_at = network.primary_up_since = None


def release_site(db, network: Network, peer_id: int) -> bool:
    """A site stops publishing `network` (deleted, or its LAN removed). Route failover: the other
    site of the pair keeps it. Returns False when nobody is left (the caller deletes the network)."""
    other = None
    if network.failover_from_peer_id is not None:  # failed over: the pair is (primary, active backup)
        other = network.failover_from_peer_id if network.peer_id == peer_id else network.peer_id
    elif network.peer_id == peer_id and network.backup_peer_id is not None:
        other = network.backup_peer_id
    if other is None or other == peer_id:
        return False
    end_failover(network)
    network.peer_id, network.backup_peer_id = other, None
    _sync_owned_subnets(db, peer_id)
    _sync_owned_subnets(db, other)
    return True


def _sync_owned_subnets(db, peer_id):
    if peer_id is None:
        return
    peer = db.get(Peer, peer_id)
    if peer and peer.peer_type == "branch_office":
        db.flush()
        peer.remote_subnets = json.dumps(sorted(n.subnet for n in db.query(Network).filter(Network.peer_id == peer_id).all()))


def create_network(db: Session, data: NetworkCreate, org_id: int | None = None) -> Network:
    from app.models.organization import DEFAULT_ORG_ID

    org_id = org_id or DEFAULT_ORG_ID
    _validate_gateway(db, data.peer_id, data.gateway_ip, org_id)
    from app.models.server_config import ServerConfig
    cfg = db.query(ServerConfig).first()
    if cfg and ipaddress.ip_network(data.subnet).overlaps(ipaddress.ip_network(cfg.address, strict=False)):
        raise HTTPException(409, "La red se solapa con el segmento de túneles VPN")
    from app.services.overlay_service import overlapping_overlay
    if overlay := overlapping_overlay(db, data.subnet):
        raise HTTPException(409, f"La red se solapa con la red VPN {overlay.name}")
    if data.is_default:
        db.query(Network).filter(Network.is_default == True, Network.org_id == org_id).update({"is_default": False})

    network = Network(**data.model_dump(), org_id=org_id)
    db.add(network)
    db.flush()
    # New networks are reachable for everyone (of the organization) out of the box; tighten later in Firewall.
    all_group = ensure_all_group(db, org_id)
    if not db.query(GroupNetworkAccess).filter_by(group_id=all_group.id, network_id=network.id).first():
        db.add(GroupNetworkAccess(group_id=all_group.id, network_id=network.id, action="allow"))
    _sync_owned_subnets(db, network.peer_id)
    db.commit()
    db.refresh(network)
    return network


def update_network(db: Session, network: Network, data: NetworkUpdate) -> Network:
    updates = data.model_dump(exclude_unset=True)
    updates = {key: value for key, value in updates.items()
               if value is not None or key in {"peer_id", "gateway_ip", "description", "backup_peer_id"}}
    old_peer_id = network.peer_id
    _validate_gateway(db, updates.get("peer_id", network.peer_id), updates.get("gateway_ip", network.gateway_ip),
                      network.org_id)
    if updates.get("is_default"):
        db.query(Network).filter(Network.id != network.id, Network.is_default == True,
                                 Network.org_id == network.org_id).update(
            {"is_default": False}
        )
    on_backup = network.failover_from_peer_id is not None
    if "peer_id" in updates and (on_backup or updates["peer_id"] != old_peer_id):
        end_failover(network)  # the gateway the admin picks is the new primary, also during a failover
    elif on_backup and "backup_peer_id" in updates and updates["backup_peer_id"] != network.backup_peer_id:
        # The site in use is no longer the backup: back to the primary; the next evaluation fails
        # over to the new backup if the primary is still down.
        network.peer_id = network.failover_from_peer_id
        end_failover(network)
    for key, value in updates.items():
        setattr(network, key, value)
    primary = db.get(Peer, network.peer_id) if network.peer_id else None
    if network.gateway_ip or primary is None or primary.peer_type != "branch_office":
        if updates.get("backup_peer_id") is not None:
            _validate_backup(db, network, network.backup_peer_id)  # 422: the gateway is not a site
        network.backup_peer_id = None  # a backup only applies while the gateway is a site
    elif "backup_peer_id" in updates:
        _validate_backup(db, network, network.backup_peer_id)
    if network.backup_peer_id is not None and network.backup_peer_id == network.peer_id \
            and network.failover_from_peer_id is None:
        network.backup_peer_id = None  # the old backup is now the primary
    _sync_owned_subnets(db, old_peer_id)
    _sync_owned_subnets(db, network.peer_id)
    db.commit()
    db.refresh(network)
    return network


def _check_peers(db: Session, network: Network, peer_ids) -> None:
    from app.services.tenancy import require_org_refs

    require_org_refs(db, Peer, peer_ids, network.org_id, "Peer not found")


def add_peer_to_network(db: Session, network: Network, peer_id: int) -> Network:
    _check_peers(db, network, [peer_id])
    existing = db.query(PeerNetworkAccess).filter(
        PeerNetworkAccess.peer_id == peer_id,
        PeerNetworkAccess.network_id == network.id,
    ).first()
    if not existing:
        db.add(PeerNetworkAccess(peer_id=peer_id, network_id=network.id))
        db.commit()
    db.refresh(network)
    return network


def remove_peer_from_network(db: Session, network: Network, peer_id: int) -> Network:
    access = db.query(PeerNetworkAccess).filter(
        PeerNetworkAccess.peer_id == peer_id,
        PeerNetworkAccess.network_id == network.id,
    ).first()
    if access:
        db.delete(access)
        db.commit()
    db.refresh(network)
    return network


def assign_peers_to_network(db: Session, network: Network, peer_ids: list[int]) -> Network:
    _check_peers(db, network, peer_ids)
    db.query(PeerNetworkAccess).filter(
        PeerNetworkAccess.network_id == network.id
    ).delete()
    for pid in peer_ids:
        db.add(PeerNetworkAccess(peer_id=pid, network_id=network.id))
    db.commit()
    db.refresh(network)
    return network


def delete_network(db: Session, network: Network) -> None:
    db.query(PeerNetworkAccess).filter(
        PeerNetworkAccess.network_id == network.id
    ).delete()
    from app.models.group import GroupNetworkAccess
    from app.models.user import UserNetworkAccess
    from app.models.peer import PeerOverride
    for model in (GroupNetworkAccess, UserNetworkAccess, PeerOverride):
        db.query(model).filter(model.network_id == network.id).delete(synchronize_session=False)
    db.query(Peer).filter(Peer.network_id == network.id).update({"network_id": None}, synchronize_session=False)
    old_peer_id = network.peer_id
    # Let database cascades delete assignments rather than nulling required FKs.
    db.expire(network, ["peer_access", "group_access", "user_access"])
    db.query(Network).filter(Network.id == network.id).delete(synchronize_session=False)
    _sync_owned_subnets(db, old_peer_id)
    db.commit()


def check_conflict(
    db: Session, subnet: str, exclude_id: int | None = None, org_id: int | None = None
) -> tuple[bool, str | None]:
    """Subnets are unique on the hub (one routing table): every organization counts,
    but another organization's network is never named (org_id: the caller's)."""
    query = db.query(Network)
    if exclude_id:
        query = query.filter(Network.id != exclude_id)

    for existing in query.all():
        if subnets_overlap(subnet, existing.subnet):
            if org_id is not None and existing.org_id != org_id:
                return True, "—"
            return True, existing.name

    return False, None
