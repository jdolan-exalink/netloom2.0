"""Accesos: the group x network matrix, atomic batch edits and the access checker."""
import ipaddress

from sqlalchemy.orm import Session

from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.peer import Peer, PeerNetworkAccess, PeerOverride
from app.models.user import User, UserNetworkAccess
from app.models.server_config import ServerConfig
from app.schemas.access import (
    AccessCell,
    AccessChange,
    AccessCheckResult,
    AccessVia,
    AccessGroup,
    AccessMatrix,
    AccessNetwork,
)
from app.services import audit_service
from app.services.membership import effective_groups
from app.services.policy_compiler import compile_access
from app.services.sync_service import apply_permission_changes


class AccessError(ValueError):
    """A change or check refers to a group, network or device that does not exist."""


def _firewall_enabled(db: Session) -> bool:
    cfg = db.query(ServerConfig).first()
    return bool(cfg and cfg.firewall_enabled)


def get_matrix(db: Session) -> AccessMatrix:
    groups = db.query(PeerGroup).order_by(PeerGroup.name).all()
    counts: dict[int, int] = {}
    for gids in effective_groups(db).values():
        for g in gids:
            counts[g] = counts.get(g, 0) + 1
    networks = db.query(Network).order_by(Network.name).all()
    cells = db.query(GroupNetworkAccess).order_by(GroupNetworkAccess.group_id, GroupNetworkAccess.network_id).all()
    return AccessMatrix(
        firewall_enabled=_firewall_enabled(db),
        groups=[AccessGroup(id=g.id, name=g.name, device_count=counts.get(g.id, 0)) for g in groups],
        networks=[
            AccessNetwork(id=n.id, name=n.name, subnet=n.subnet, site_name=n.peer.name if n.peer else None)
            for n in networks
        ],
        cells=[
            AccessCell(group_id=c.group_id, network_id=c.network_id, action=c.action)
            for c in cells
            if c.action in ("allow", "deny")
        ],
    )


def apply_changes(db: Session, changes: list[AccessChange], user_id: int | None) -> AccessMatrix:
    group_ids = {g for (g,) in db.query(PeerGroup.id).all()}
    network_ids = {n for (n,) in db.query(Network.id).all()}
    bad = [c for c in changes if c.group_id not in group_ids or c.network_id not in network_ids]
    if bad:
        raise AccessError(f"Unknown group or network in {len(bad)} change(s)")

    try:
        for c in changes:
            row = db.query(GroupNetworkAccess).filter_by(group_id=c.group_id, network_id=c.network_id).first()
            if c.action == "none":
                if row:
                    db.delete(row)
            elif row:
                row.action = c.action
            else:
                db.add(GroupNetworkAccess(group_id=c.group_id, network_id=c.network_id, action=c.action))
        db.commit()
    except Exception:
        db.rollback()
        raise

    if changes:
        audit_service.log(
            db,
            "access.matrix_update",
            user_id=user_id,
            target_type="access",
            details={"changes": [c.model_dump() for c in changes]},
        )
        apply_permission_changes(db)
    return get_matrix(db)


def check(db: Session, peer_id: int, ip: str) -> AccessCheckResult:
    addr = ipaddress.ip_address(ip)
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    if peer is None:
        raise AccessError("Unknown device")

    candidates = [n for n in db.query(Network).all() if addr in ipaddress.ip_network(n.subnet, strict=False)]
    net = max(candidates, key=lambda n: ipaddress.ip_network(n.subnet, strict=False).prefixlen, default=None)
    where = {"network_id": net.id, "network_name": net.name} if net else {}

    if not peer.is_enabled or peer.revoked_at is not None:
        return AccessCheckResult(allowed=False, reason="disabled", **where)
    if not _firewall_enabled(db):
        return AccessCheckResult(allowed=True, reason="firewall_off", **where)
    access = compile_access(db, peer.id)
    cidrs = [ipaddress.ip_network(c, strict=False) for c in access.full]
    allowed = any(addr in c for c in cidrs)
    matching_ports = sorted(rule.label for rule in access.port_allow if rule.matches(ip))
    if matching_ports and not allowed:
        allowed = True
    if net is None:
        # Resource (/32 or port) rules can allow addresses outside every network.
        if allowed:
            return AccessCheckResult(allowed=True, reason="allowed", via=[AccessVia(kind="ip_rule")], ports=matching_ports)
        return AccessCheckResult(allowed=False, reason="no_network")

    group_ids = sorted(effective_groups(db).get(peer.id, set()))
    rules = (
        db.query(GroupNetworkAccess, PeerGroup.name)
        .join(PeerGroup, PeerGroup.id == GroupNetworkAccess.group_id)
        .filter(GroupNetworkAccess.network_id == net.id, GroupNetworkAccess.group_id.in_(group_ids or [-1]))
        .all()
    )
    user = db.query(User).filter(User.id == peer.user_id).first() if peer.user_id else None
    user_rule = (
        db.query(UserNetworkAccess).filter_by(user_id=user.id, network_id=net.id).first() if user else None
    )
    override = db.query(PeerOverride).filter_by(peer_id=peer.id, network_id=net.id).first()
    direct = db.query(PeerNetworkAccess).filter_by(peer_id=peer.id, network_id=net.id).first()

    def sources(action: str) -> list[AccessVia]:
        out: list[AccessVia] = []
        if override and override.action == action:
            out.append(AccessVia(kind="override"))
        if action == "allow" and direct:
            out.append(AccessVia(kind="direct"))
        if user_rule and user_rule.action == action:
            out.append(AccessVia(kind="user", name=user.username))
        out += [AccessVia(kind="group", name=name) for rule, name in rules if rule.action == action]
        return out

    if allowed:
        via = sources("allow") or [AccessVia(kind="ip_rule" if matching_ports else "policy")]
        return AccessCheckResult(allowed=True, reason="allowed", via=via, ports=matching_ports, **where)
    denies = sources("deny")
    if denies:
        return AccessCheckResult(allowed=False, reason="denied", via=denies, **where)
    return AccessCheckResult(allowed=False, reason="no_rule", **where)
