import json
import logging

from sqlalchemy.orm import Session

from app.models.peer import Peer, PeerOverride
from app.models.group import PeerGroup, PeerGroupMember, Policy
from app.models.network import Network
from app.models.user import User
from app.models.user_group import UserGroup
from app.schemas.peer import BranchOfficeCreate, PeerOverrideCreate, PeerUpdate, RoadWarriorCreate
from app.services import wg_service
from app.services.auth_service import hash_password
from app.services.membership import ensure_all_group, grant_default_all_group
from app.services.policy_compiler import compile_allowed_cidrs
from app.utils.ip_utils import get_next_available_ip
from app.utils.wg_keygen import safe_generate_keypair
from app.config import settings
from app.models.organization import DEFAULT_ORG_ID

logger = logging.getLogger(__name__)


def _get_used_ips(db: Session, exclude_peer_id: int | None = None) -> list[str]:
    query = db.query(Peer.assigned_ip)
    if exclude_peer_id:
        query = query.filter(Peer.id != exclude_peer_id)
    return [row[0] for row in query.all()]


def _assign_groups(db: Session, peer_id: int, group_ids: list[int]) -> None:
    for group_id in group_ids:
        db.add(PeerGroupMember(peer_id=peer_id, group_id=group_id))


def _ensure_all_group(db: Session, org_id: int = DEFAULT_ORG_ID) -> int:
    """Ensure the organization's 'All' group exists and return its ID."""
    return ensure_all_group(db, org_id).id


def _check_groups(db: Session, group_ids, org_id: int) -> None:
    """Groups named in a request must exist in the peer's organization."""
    wanted = {g for g in (group_ids or []) if g is not None}
    if not wanted:
        return
    found = {row[0] for row in db.query(PeerGroup.id).filter(PeerGroup.id.in_(wanted), PeerGroup.org_id == org_id).all()}
    if found != wanted:
        raise ValueError("Grupo no encontrado")


def _check_network(db: Session, network_id, org_id: int) -> None:
    if network_id and not db.query(Network).filter(Network.id == network_id, Network.org_id == org_id).first():
        raise ValueError(f"Network {network_id} not found")


def _ensure_all_to_all_policy(db: Session, group_id: int) -> None:
    """Ensure an allow-both policy exists from the group to itself."""
    existing = db.query(Policy).filter(
        Policy.source_group_id == group_id,
        Policy.dest_group_id == group_id,
        Policy.direction == "both",
    ).first()
    if not existing:
        db.add(Policy(
            source_group_id=group_id,
            dest_group_id=group_id,
            direction="both",
            action="allow",
            org_id=db.get(PeerGroup, group_id).org_id,
        ))


def _create_branch_group_and_policies(db: Session, peer: Peer) -> int:
    """
    When a branch office is created, auto-create a group named '{name}-lan'
    and set up all-to-all policies with the 'All' group.
    Returns the new group ID.
    """
    group_name = f"{peer.name}-lan"
    org_id = peer.org_id or DEFAULT_ORG_ID

    existing = db.query(PeerGroup).filter(PeerGroup.name == group_name, PeerGroup.org_id == org_id).first()
    if existing:
        db.add(PeerGroupMember(peer_id=peer.id, group_id=existing.id))
        return existing.id
    
    group = PeerGroup(name=group_name, description=f"Auto-created for branch office '{peer.name}'", org_id=org_id)
    db.add(group)
    db.flush()
    
    db.add(PeerGroupMember(peer_id=peer.id, group_id=group.id))
    
    all_group_id = _ensure_all_group(db, org_id)
    
    _ensure_all_to_all_policy(db, all_group_id)
    
    db.add(Policy(
        source_group_id=all_group_id,
        dest_group_id=group.id,
        direction="both",
        action="allow",
        org_id=org_id,
    ))
    db.add(Policy(
        source_group_id=group.id,
        dest_group_id=all_group_id,
        direction="both",
        action="allow",
        org_id=org_id,
    ))
    db.add(Policy(
        source_group_id=group.id,
        dest_group_id=group.id,
        direction="both",
        action="allow",
        org_id=org_id,
    ))
    
    return group.id


def _bump_config_changed(db: Session) -> None:
    """Update last_config_changed_at to signal all peers are out of sync."""
    from datetime import datetime, timezone
    from app.models.server_config import ServerConfig
    cfg = db.query(ServerConfig).first()
    if cfg:
        cfg.last_config_changed_at = datetime.now(timezone.utc)


def _create_peer_networks(db: Session, peer: Peer, remote_subnets: list[str] | None = None) -> None:
    """
    For branch_office peers: create Network records for each remote subnet,
    linked to the peer as the gateway (peer_id).
    Roadwarriors do not own networks, so this is a no-op for them.
    """
    if peer.peer_type != "branch_office" or not remote_subnets:
        return

    for subnet in remote_subnets:
        existing = db.query(Network).filter(Network.subnet == subnet).first()
        if existing:
            if existing.peer_id is None:
                existing.peer_id = peer.id
            continue
        network = Network(
            name=f"{peer.name} — {subnet}",
            subnet=subnet,
            description=f"Auto-created for branch office '{peer.name}'",
            network_type="lan",
            is_default=False,
            peer_id=peer.id,
            org_id=peer.org_id or DEFAULT_ORG_ID,
        )
        db.add(network)


def _validate_remote_subnets(db, subnets, peer_id=None, org_id=None):
    import ipaddress
    from app.models.server_config import ServerConfig
    cfg = db.query(ServerConfig).first()
    targets = [ipaddress.IPv4Network(s, strict=True) for s in subnets]
    if len(targets) != len(set(targets)):
        raise ValueError("Subredes duplicadas")
    for i, target in enumerate(targets):
        if cfg and target.overlaps(ipaddress.ip_network(cfg.address, strict=False)):
            raise ValueError("La LAN se solapa con la red de túneles")
        from app.services.overlay_service import overlapping_overlay
        if overlay := overlapping_overlay(db, str(target)):
            raise ValueError(f"La LAN se solapa con la red VPN {overlay.name}")
        if any(target.overlaps(other) for other in targets[:i]):
            raise ValueError("Las subredes de la sucursal se solapan")
        for network in db.query(Network).all():
            if network.peer_id == peer_id and peer_id is not None:
                continue
            same_org = org_id is None or network.org_id == org_id
            if (same_org and network.peer_id is None and network.gateway_ip is None
                    and target == ipaddress.ip_network(network.subnet)):
                continue  # A previously registered, unassigned LAN can be claimed by its router.
            if target.overlaps(ipaddress.ip_network(network.subnet)):
                if not same_org:  # never name another organization's network
                    raise ValueError("La subred se solapa con una red existente")
                raise ValueError(f"La subred se solapa con {network.name}")


def _resolve_overlay(db: Session, overlay_id: int | None, org_id: int | None = None):
    """The extra overlay a new peer joins (None: the default overlay, wg0, shared by every organization)."""
    if not overlay_id:
        return None
    from app.models.overlay import Overlay
    overlay = db.get(Overlay, overlay_id)
    if overlay is None or (org_id is not None and overlay.org_id != org_id):
        raise ValueError(f"Red VPN {overlay_id} no encontrada")
    return overlay


def _allocate_ip(db: Session, overlay) -> str:
    if overlay is None:
        return get_next_available_ip(settings.subnet, _get_used_ips(db))
    from app.services.overlay_service import allocate_ip
    return allocate_ip(db, overlay)


def _resolve_login_user(db: Session, username: str, password: str | None,
                        org_id: int = DEFAULT_ORG_ID) -> tuple[User, bool]:
    """Return a local login account of the organization and whether it was created now."""
    normalized = username.strip().lower()
    user = db.query(User).filter(User.username == normalized).first()
    if user:
        if user.org_id != org_id:
            # Usernames are global: never reveal or link an account of another organization.
            raise ValueError("Ese nombre de usuario no está disponible")
        if not user.is_active:
            raise ValueError("El usuario existe pero está desactivado")
        return user, False

    if not password:
        raise ValueError("La contraseña es obligatoria para crear el usuario")
    user = User(
        username=normalized,
        password_hash=hash_password(password),
        is_active=True,
        is_admin=False,
        must_change_password=True,
        auth_source="local",
        org_id=org_id,
    )
    db.add(user)
    db.flush()
    grant_default_all_group(db, user.id, org_id)
    return user, True


def create_roadwarrior(db: Session, data: RoadWarriorCreate, created_by: int, owner_user_id: int | None = None,
                       org_id: int | None = None) -> Peer:
    """org_id None: the owner's organization (or Default without an owner)."""
    owner_user = None
    owner_created = False
    if owner_user_id is not None:
        owner_user = db.query(User).filter(User.id == owner_user_id).first()
        if not owner_user or (org_id is not None and owner_user.org_id != org_id):
            raise ValueError("Usuario no encontrado")
        org_id = owner_user.org_id
    org_id = org_id or DEFAULT_ORG_ID
    if owner_user is None and data.username:
        owner_user, owner_created = _resolve_login_user(db, data.username, data.password, org_id)

    network_id = data.network_id or None
    _check_network(db, network_id, org_id)
    _check_groups(db, data.group_ids, org_id)

    overlay = _resolve_overlay(db, getattr(data, "overlay_id", None), org_id)
    assigned_ip = _allocate_ip(db, overlay)
    private_key, public_key = safe_generate_keypair()

    peer = Peer(
        name=data.name,
        user_id=owner_user.id if owner_user else None,
        peer_type="roadwarrior",
        device_type=data.device_type,
        private_key=private_key,
        public_key=public_key,
        assigned_ip=assigned_ip,
        overlay_id=overlay.id if overlay else None,
        network_id=network_id,
        tunnel_mode=data.tunnel_mode,
        dns=data.dns,
        persistent_keepalive=data.persistent_keepalive,
        is_enabled=True,
        created_by=created_by,
        org_id=org_id,
    )
    db.add(peer)
    db.flush()

    group_ids = list(data.group_ids) if data.group_ids else []
    if owner_user is not None and owner_created and group_ids:
        # The wizard's group step defines the new person's access profile.
        db.query(UserGroup).filter(UserGroup.user_id == owner_user.id).delete()
        for group_id in group_ids:
            db.add(UserGroup(user_id=owner_user.id, group_id=group_id))
        group_ids = []

    if not group_ids and owner_user is None:
        all_group_id = _ensure_all_group(db, org_id)
        group_ids.append(all_group_id)
        _ensure_all_to_all_policy(db, all_group_id)

    _assign_groups(db, peer.id, group_ids)
    _create_peer_networks(db, peer)
    
    db.commit()
    db.refresh(peer)

    wg_service.apply_config(db)

    return peer


def create_branch_office(db: Session, data: BranchOfficeCreate, created_by: int, org_id: int | None = None) -> Peer:
    org_id = org_id or DEFAULT_ORG_ID
    _validate_remote_subnets(db, data.remote_subnets, org_id=org_id)
    network_id = data.network_id or None
    _check_network(db, network_id, org_id)
    _check_groups(db, data.group_ids, org_id)

    overlay = _resolve_overlay(db, getattr(data, "overlay_id", None), org_id)
    assigned_ip = _allocate_ip(db, overlay)
    private_key, public_key = safe_generate_keypair()

    peer = Peer(
        name=data.name,
        peer_type="branch_office",
        device_type=data.device_type,
        private_key=private_key,
        public_key=public_key,
        assigned_ip=assigned_ip,
        overlay_id=overlay.id if overlay else None,
        network_id=network_id,
        tunnel_mode="split",
        remote_subnets=json.dumps(data.remote_subnets),
        dns=data.dns,
        persistent_keepalive=data.persistent_keepalive,
        is_enabled=True,
        created_by=created_by,
        org_id=org_id,
    )
    db.add(peer)
    db.flush()

    _create_peer_networks(db, peer, data.remote_subnets)
    
    group_ids = list(data.group_ids) if data.group_ids else []
    if not group_ids:
        _create_branch_group_and_policies(db, peer)
    else:
        _assign_groups(db, peer.id, group_ids)
    
    db.commit()
    db.refresh(peer)

    _bump_config_changed(db)
    db.commit()

    wg_service.apply_config(db)

    return peer


def list_peers(db: Session, peer_type: str | None = None, scope=None) -> list[Peer]:
    from app.services.tenancy import scoped

    query = scoped(db.query(Peer), Peer, scope)
    if peer_type:
        query = query.filter(Peer.peer_type == peer_type)
    return query.order_by(Peer.name).all()


def get_peer(db: Session, peer_id: int, scope=None) -> Peer | None:
    """The peer, or None when it does not exist or belongs to another organization than `scope`."""
    from app.services.tenancy import scoped

    return scoped(db.query(Peer), Peer, scope).filter(Peer.id == peer_id).first()


def update_peer(db: Session, peer: Peer, data: PeerUpdate) -> Peer:
    update_data = data.model_dump(exclude_none=True)
    username = update_data.pop("username", None)
    password = update_data.pop("password", None)
    org_id = peer.org_id or DEFAULT_ORG_ID
    if "user_id" in update_data and update_data["user_id"] is not None:
        owner = db.get(User, update_data["user_id"])
        if owner is None or owner.org_id != org_id:
            raise ValueError("Usuario no encontrado")
    if username:
        owner, _ = _resolve_login_user(db, username, password, org_id)
        peer.user_id = owner.id

    # The LAN association is optional, and an explicit null clears it (exclude_none drops it).
    if "network_id" in data.model_fields_set:
        update_data["network_id"] = data.network_id
        if data.network_id is not None:
            _check_network(db, data.network_id, org_id)

    if "remote_subnets" in update_data:
        new_subnets = update_data.pop("remote_subnets")
        if peer.peer_type != "branch_office":
            raise ValueError("Sólo las sucursales pueden anunciar subredes")
        _validate_remote_subnets(db, new_subnets, peer.id, org_id=org_id)
        old_subnets = json.loads(peer.remote_subnets) if peer.remote_subnets else []
        
        peer.remote_subnets = json.dumps(new_subnets)
        
        added = set(new_subnets) - set(old_subnets)
        removed = set(old_subnets) - set(new_subnets)
        
        for subnet in removed:
            network = db.query(Network).filter(
                Network.subnet == subnet,
                Network.peer_id == peer.id,
            ).first()
            if network:
                from app.services.network_service import delete_network, release_site
                if not release_site(db, network, peer.id):  # route failover: the other site keeps it
                    delete_network(db, network)
        
        for subnet in added:
            existing = db.query(Network).filter(Network.subnet == subnet).first()
            if existing:
                if existing.peer_id is None:
                    existing.peer_id = peer.id
            else:
                db.add(Network(
                    name=f"{peer.name} — {subnet}",
                    subnet=subnet,
                    description=f"Auto-created for branch office '{peer.name}'",
                    network_type="lan",
                    is_default=False,
                    peer_id=peer.id,
                    org_id=org_id,
                ))
    
    if "overlay_id" in data.model_fields_set:
        update_data.pop("overlay_id", None)
        _move_to_overlay(db, peer, data.overlay_id)

    for key, value in update_data.items():
        setattr(peer, key, value)
    if "remote_subnets" in data.model_fields_set:
        peer.remote_subnets = json.dumps(data.remote_subnets)
    
    db.commit()
    db.refresh(peer)
    _bump_config_changed(db)
    db.commit()
    wg_service.apply_config(db)
    return peer


def _move_to_overlay(db: Session, peer: Peer, overlay_id: int | None) -> None:
    """Moving a device to another VPN network re-addresses it in that network's subnet.

    Its tunnel IP, server key, endpoint and port change, so the device must fetch its
    configuration again (managed agents do it on their own: the revision changes).
    """
    overlay_id = overlay_id or None
    if overlay_id == peer.overlay_id:
        return
    if peer.is_system or peer.peer_type == "server":
        raise ValueError("El servidor VPN no cambia de red")
    from app.models.server_config import ServerConfig
    cfg = db.query(ServerConfig).first()
    if overlay_id is not None and cfg and cfg.exit_peer_id == peer.id:
        raise ValueError("Este equipo es la salida a internet: quitalo de ahí antes de moverlo de red")
    overlay = _resolve_overlay(db, overlay_id, peer.org_id)
    from app.services.overlay_service import allocate_ip
    peer.assigned_ip = allocate_ip(db, overlay, exclude_peer_id=peer.id) if overlay else get_next_available_ip(
        settings.subnet, _get_used_ips(db, exclude_peer_id=peer.id))
    peer.overlay_id = overlay_id
    # Mesh candidates were learned on the old interface.
    peer.mesh_reported_at = None


def revoke_peer(db: Session, peer: Peer) -> None:
    if peer.is_system:
        raise ValueError("Cannot delete system peer (VPN server)")
    from sqlalchemy import or_

    from app.services.network_service import delete_network, release_site
    for network in db.query(Network).filter(Network.peer_id == peer.id).all():
        if not release_site(db, network, peer.id):  # route failover: the other site keeps it
            delete_network(db, network)
    for network in db.query(Network).filter(or_(Network.backup_peer_id == peer.id,
                                                Network.failover_from_peer_id == peer.id)).all():
        if network.failover_from_peer_id == peer.id:
            network.backup_peer_id = None  # the backup in use becomes the only gateway
            from app.services.network_service import end_failover
            end_failover(network)
        else:
            network.backup_peer_id = None
    db.delete(peer)
    db.commit()
    wg_service.apply_config(db)


class PendingApproval(ValueError):
    """A new device waiting for approval: Approve, not the on/off switch, lets it in."""


def toggle_peer(db: Session, peer: Peer) -> Peer:
    if getattr(peer, "approval_status", "approved") == "pending":
        raise PendingApproval("Aprobá el equipo antes de encenderlo")
    peer.is_enabled = not peer.is_enabled
    peer.disabled_with_owner = False
    if peer.is_enabled:
        peer.revoked_at = None
    db.commit()
    db.refresh(peer)
    wg_service.apply_config(db)
    return peer


class ClientManagedKey(ValueError):
    """The device keeps its own private key: the server cannot produce or replace it."""


CLIENT_KEY_MESSAGE = (
    "Este equipo genera y guarda su propia clave privada: el servidor no la tiene. "
    "La clave se rota desde el agente del equipo."
)


def adopt_client_key(db: Session, peer: Peer, public_key: str) -> Peer:
    """Switch the peer to a key pair generated on the device. Only the public key reaches us."""
    from datetime import datetime, timezone

    from app.utils.wg_keygen import is_valid_public_key

    public_key = public_key.strip()
    if not is_valid_public_key(public_key):
        raise ValueError("Clave pública de WireGuard inválida")
    if peer.key_source == "client" and peer.public_key == public_key:
        return peer
    clash = db.query(Peer.id).filter(Peer.public_key == public_key, Peer.id != peer.id).first()
    if clash:
        raise ValueError("Esa clave pública ya la usa otro equipo")
    peer.public_key = public_key
    peer.private_key = ""
    peer.key_source = "client"
    peer.key_rotated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    # A key request made against the previous key no longer applies (device approval).
    peer.pending_public_key = None
    db.commit()
    db.refresh(peer)
    wg_service.apply_config(db)
    return peer


def regenerate_keys(db: Session, peer: Peer) -> Peer:
    if peer.key_source == "client":
        raise ClientManagedKey(CLIENT_KEY_MESSAGE)
    private_key, public_key = safe_generate_keypair()
    peer.private_key = private_key
    peer.public_key = public_key
    from datetime import datetime, timezone
    peer.key_rotated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    db.refresh(peer)
    wg_service.apply_config(db)
    return peer


def upsert_override(db: Session, peer: Peer, data: PeerOverrideCreate) -> PeerOverride:
    _check_network(db, data.network_id, peer.org_id)
    existing = db.query(PeerOverride).filter(
        PeerOverride.peer_id == peer.id,
        PeerOverride.network_id == data.network_id,
    ).first()
    if existing:
        existing.action = data.action
        existing.reason = data.reason
        db.commit()
        db.refresh(existing)
        from app.services.sync_service import apply_permission_changes
        apply_permission_changes(db)
        return existing

    override = PeerOverride(
        peer_id=peer.id,
        network_id=data.network_id,
        action=data.action,
        reason=data.reason,
    )
    db.add(override)
    db.commit()
    db.refresh(override)
    from app.services.sync_service import apply_permission_changes
    apply_permission_changes(db)
    return override


def delete_override(db: Session, peer_id: int, network_id: int) -> bool:
    override = db.query(PeerOverride).filter(
        PeerOverride.peer_id == peer_id,
        PeerOverride.network_id == network_id,
    ).first()
    if not override:
        return False
    db.delete(override)
    db.commit()
    from app.services.sync_service import apply_permission_changes
    apply_permission_changes(db)
    return True
