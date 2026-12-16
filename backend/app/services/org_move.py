"""Move people and devices to another organization (superadmins). See docs/MULTITENANT.md.

Rules:
* Moving a person moves every device they own, their client sessions/devices records and API
  tokens. Their group memberships and direct LAN grants of the old organization are removed;
  they get the new organization's "All" group (like a new person there).
* Moving a device removes its group memberships, direct LAN grants/overrides and LAN
  association of the old organization. An unowned device joins the new organization's "All"
  group (like a new device there). A device owned by a person moves with that person only;
  a machine identity (enrollment key) moves along with its device.
* A device in an extra VPN network (overlay) of another organization is **refused (409)**,
  never re-addressed behind the administrator's back: move it to the default network first.
* Refused too (409): the hub itself, the internet exit gateway, and sites that publish LANs
  (their LANs, resources and policies belong to the old organization).
* Everything is checked before anything changes: either all of it moves or nothing does.
"""
from __future__ import annotations

import json
import logging

from sqlalchemy.orm import Session

from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.peer import Peer
from app.models.user import User

logger = logging.getLogger(__name__)

MACHINE = "machine"


class MoveConflict(Exception):
    """The move is refused; the message is safe to show (409)."""


def _org_name(db: Session, org_id: int) -> str:
    org = db.get(Organization, org_id)
    return org.name if org else str(org_id)


def check_peer(db: Session, peer: Peer, target_org_id: int) -> None:
    """Raise MoveConflict when the device cannot go to `target_org_id`."""
    from app.models.network import Network
    from app.models.overlay import Overlay
    from app.models.server_config import ServerConfig

    if peer.is_system or peer.peer_type == "server":
        raise MoveConflict("El servidor VPN no pertenece a ninguna organización y no se mueve")
    cfg = db.query(ServerConfig).first()
    if cfg is not None and cfg.exit_peer_id == peer.id:
        raise MoveConflict(f"«{peer.name}» es la salida a internet: quitalo de ahí antes de moverlo")
    if peer.overlay_id is not None:
        overlay = db.get(Overlay, peer.overlay_id)
        if overlay is not None and overlay.org_id != target_org_id:
            raise MoveConflict(
                f"«{peer.name}» está en la red VPN {overlay.name}, que la organización "
                f"{_org_name(db, target_org_id)} no puede usar: pasalo a la red por defecto antes de moverlo"
            )
    from sqlalchemy import or_
    if db.query(Network.id).filter(or_(Network.peer_id == peer.id, Network.backup_peer_id == peer.id,
                                       Network.failover_from_peer_id == peer.id)).first() is not None or (
        peer.peer_type == "branch_office" and json.loads(peer.remote_subnets or "[]")
    ):
        raise MoveConflict(
            f"«{peer.name}» publica LANs de su organización: quitale las subredes antes de moverlo"
        )


def _relocate_peer(db: Session, peer: Peer, target_org_id: int, owned: bool) -> None:
    from app.models.group import PeerGroup, PeerGroupMember
    from app.models.network import Network
    from app.models.peer import PeerNetworkAccess, PeerOverride
    from app.models.router_target import RouterTarget
    from app.services.peer_service import _ensure_all_group, _ensure_all_to_all_policy

    target_groups = {g for (g,) in db.query(PeerGroup.id).filter(PeerGroup.org_id == target_org_id)}
    target_networks = {n for (n,) in db.query(Network.id).filter(Network.org_id == target_org_id)}
    for m in db.query(PeerGroupMember).filter(PeerGroupMember.peer_id == peer.id).all():
        if m.group_id not in target_groups:
            db.delete(m)
    for model in (PeerNetworkAccess, PeerOverride):
        for row in db.query(model).filter(model.peer_id == peer.id).all():
            if row.network_id not in target_networks:
                db.delete(row)
    if peer.network_id is not None and peer.network_id not in target_networks:
        peer.network_id = None
    db.query(RouterTarget).filter(RouterTarget.peer_id == peer.id).update(
        {RouterTarget.org_id: target_org_id}, synchronize_session=False)
    peer.org_id = target_org_id
    peer.mesh_reported_at = None  # mesh partners were of the old organization
    peer.config_revision = (peer.config_revision or 0) + 1
    db.flush()
    if not owned:
        group_id = _ensure_all_group(db, target_org_id)
        _ensure_all_to_all_policy(db, group_id)
        if not db.query(PeerGroupMember).filter(PeerGroupMember.peer_id == peer.id,
                                                PeerGroupMember.group_id == group_id).first():
            db.add(PeerGroupMember(peer_id=peer.id, group_id=group_id))


def _relocate_user(db: Session, user: User, target_org_id: int) -> None:
    from app.models.api_token import ApiToken
    from app.models.device import Device
    from app.models.group import PeerGroup
    from app.models.network import Network
    from app.models.user import UserNetworkAccess
    from app.models.user_group import UserGroup
    from app.services.membership import grant_default_all_group

    target_groups = {g for (g,) in db.query(PeerGroup.id).filter(PeerGroup.org_id == target_org_id)}
    target_networks = {n for (n,) in db.query(Network.id).filter(Network.org_id == target_org_id)}
    for ug in db.query(UserGroup).filter(UserGroup.user_id == user.id).all():
        if ug.group_id not in target_groups:
            db.delete(ug)
    for row in db.query(UserNetworkAccess).filter(UserNetworkAccess.user_id == user.id).all():
        if row.network_id not in target_networks:
            db.delete(row)
    for model in (Device, ApiToken):
        db.query(model).filter(model.user_id == user.id).update({model.org_id: target_org_id},
                                                                synchronize_session=False)
    user.org_id = target_org_id
    db.flush()
    grant_default_all_group(db, user.id, target_org_id)
    for peer in db.query(Peer).filter(Peer.user_id == user.id).all():
        _relocate_peer(db, peer, target_org_id, owned=True)


def _check_target(db: Session, target_org_id: int) -> None:
    if db.get(Organization, target_org_id) is None:
        raise LookupError("Organization not found")


def check_user(db: Session, user: User, target_org_id: int) -> list[Peer]:
    """Raise MoveConflict when the person cannot move; return the devices that move with them."""
    if user.org_id == target_org_id:
        raise MoveConflict("Ya pertenece a esa organización")
    if user.is_superadmin and user.org_id == DEFAULT_ORG_ID:
        others = db.query(User.id).filter(User.is_superadmin == True, User.is_active == True,  # noqa: E712
                                          User.org_id == DEFAULT_ORG_ID, User.id != user.id).first()
        if others is None:
            raise MoveConflict("Es el último superadministrador de la organización Default: "
                               "designá otro antes de moverlo")
    peers = db.query(Peer).filter(Peer.user_id == user.id).all()
    for peer in peers:
        check_peer(db, peer, target_org_id)
    return peers


def move_user(db: Session, user: User, target_org_id: int) -> dict:
    _check_target(db, target_org_id)
    old = user.org_id
    peers = check_user(db, user, target_org_id)
    _relocate_user(db, user, target_org_id)
    db.commit()
    apply_changes(db)
    return {"from_org_id": old, "to_org_id": target_org_id, "peer_ids": [p.id for p in peers]}


def move_peer(db: Session, peer: Peer, target_org_id: int) -> dict:
    """Move one device. An owner person must be moved instead; a machine identity comes along."""
    _check_target(db, target_org_id)
    if peer.org_id == target_org_id:
        raise MoveConflict("Ya pertenece a esa organización")
    old = peer.org_id
    owner = db.get(User, peer.user_id) if peer.user_id is not None else None
    if owner is not None and owner.org_id != target_org_id:
        others = db.query(Peer.id).filter(Peer.user_id == owner.id, Peer.id != peer.id).first()
        if owner.auth_source != MACHINE or owner.is_admin or others is not None:
            raise MoveConflict(
                f"«{peer.name}» pertenece a {owner.username}: mové a esa persona (sus equipos van con ella)"
            )
        check_user(db, owner, target_org_id)  # the machine identity moves with its device
        _relocate_user(db, owner, target_org_id)
        moved_owner = owner.id
    else:
        check_peer(db, peer, target_org_id)
        _relocate_peer(db, peer, target_org_id, owned=owner is not None)
        moved_owner = None
    db.commit()
    apply_changes(db)
    return {"from_org_id": old, "to_org_id": target_org_id, "owner_moved": moved_owner}


def apply_changes(db: Session) -> None:
    """Same as other peer mutations: mark configs changed, rebuild WireGuard and the firewall."""
    from app.services import wg_service
    from app.services.peer_service import _bump_config_changed
    from app.services.sync_service import apply_permission_changes

    _bump_config_changed(db)
    db.commit()
    from app.services import posture_service
    try:
        posture_service.refresh(db, apply=False)  # per-rule posture checks are per organization
    except Exception:  # never skip the apply below
        db.rollback()
        logger.exception("No se pudo reevaluar la postura tras mover a otra organización")
    try:
        wg_service.apply_config(db)
        apply_permission_changes(db)
    except Exception:  # the move is saved; the apply is retried by the next change / sync
        logger.exception("No se pudo aplicar la configuración tras mover a otra organización")
