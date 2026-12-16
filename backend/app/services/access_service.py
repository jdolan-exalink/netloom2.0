"""Accesos: the group x network matrix, atomic batch edits and the access checker."""
import ipaddress
from datetime import timezone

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


def get_matrix(db: Session, org_id: int | None = None) -> AccessMatrix:
    """org_id None: every organization (superadmin); cells never pair two organizations."""
    gq = db.query(PeerGroup)
    nq = db.query(Network)
    if org_id is not None:
        gq = gq.filter(PeerGroup.org_id == org_id)
        nq = nq.filter(Network.org_id == org_id)
    groups = gq.order_by(PeerGroup.name).all()
    counts: dict[int, int] = {}
    for gids in effective_groups(db).values():
        for g in gids:
            counts[g] = counts.get(g, 0) + 1
    networks = nq.order_by(Network.name).all()
    group_ids = {g.id for g in groups}
    network_ids = {n.id for n in networks}
    from sqlalchemy.orm import selectinload
    cells = [
        c for c in db.query(GroupNetworkAccess).options(selectinload(GroupNetworkAccess.posture_checks)).order_by(GroupNetworkAccess.group_id, GroupNetworkAccess.network_id).all()
        if c.group_id in group_ids and c.network_id in network_ids
    ]
    return AccessMatrix(
        firewall_enabled=_firewall_enabled(db),
        groups=[AccessGroup(id=g.id, name=g.name, device_count=counts.get(g.id, 0), org_id=g.org_id) for g in groups],
        networks=[
            AccessNetwork(id=n.id, name=n.name, subnet=n.subnet, site_name=n.peer.name if n.peer else None)
            for n in networks
        ],
        cells=[
            AccessCell(group_id=c.group_id, network_id=c.network_id, action=c.action,
                       posture_check_ids=c.posture_check_ids)
            for c in cells
            if c.action in ("allow", "deny")
        ],
    )


def apply_changes(db: Session, changes: list[AccessChange], user_id: int | None,
                  org_id: int | None = None) -> AccessMatrix:
    gq, nq = db.query(PeerGroup.id, PeerGroup.org_id), db.query(Network.id, Network.org_id)
    if org_id is not None:
        gq, nq = gq.filter(PeerGroup.org_id == org_id), nq.filter(Network.org_id == org_id)
    group_org = dict(gq.all())
    network_org = dict(nq.all())
    # Unknown, out of scope, or a group and a network of two different organizations.
    bad = [c for c in changes if c.group_id not in group_org or c.network_id not in network_org
           or group_org[c.group_id] != network_org[c.network_id]]
    if bad:
        raise AccessError(f"Unknown group or network in {len(bad)} change(s)")
    from app.services.posture_check_service import PostureCheckError, resolve
    checks = {}
    for i, c in enumerate(changes):
        if c.posture_check_ids is not None and c.action != "none":
            try:
                checks[i] = resolve(db, c.posture_check_ids, group_org[c.group_id], c.action)
            except PostureCheckError as e:
                raise AccessError(str(e)) from e

    try:
        for i, c in enumerate(changes):
            row = db.query(GroupNetworkAccess).filter_by(group_id=c.group_id, network_id=c.network_id).first()
            if c.action == "none":
                if row:
                    db.delete(row)
                continue
            if row is None:
                row = GroupNetworkAccess(group_id=c.group_id, network_id=c.network_id, action=c.action)
                db.add(row)
            row.action = c.action
            if i in checks:
                row.posture_checks = checks[i]
            elif c.action != "allow":
                row.posture_checks = []  # an allow that becomes a deny lets go of its checks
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
            details={"changes": [c.model_dump(exclude_none=True) for c in changes]},
            org_id=group_org[changes[0].group_id],
        )
        apply_permission_changes(db)
    return get_matrix(db, org_id)


def check(db: Session, peer_id: int, ip: str, org_id: int | None = None) -> AccessCheckResult:
    addr = ipaddress.ip_address(ip)
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    if peer is None or (org_id is not None and peer.org_id != org_id):
        raise AccessError("Unknown device")

    candidates = [n for n in db.query(Network).filter(Network.org_id == peer.org_id).all()
                  if addr in ipaddress.ip_network(n.subnet, strict=False)]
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
        failing = _posture_blocks(access, ip, None)
        if failing and _allowed_without_posture(db, peer.id, ip):
            return AccessCheckResult(allowed=False, reason="posture", via=failing)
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
    # Cells left out by per-rule posture checks do not decide anything.
    skipped_cells = {s.rule_id for s in access.skipped if s.kind == "access"}
    rules = [(rule, name) for rule, name in rules if rule.id not in skipped_cells]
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
    failing = _posture_blocks(access, ip, net.id)
    if failing:
        if _allowed_without_posture(db, peer.id, ip):
            return AccessCheckResult(allowed=False, reason="posture", via=failing, **where)
        # Passing the checks would not help: a rule between groups blocks it anyway.
        return AccessCheckResult(allowed=False, reason="denied", via=[AccessVia(kind="policy")], **where)
    return AccessCheckResult(allowed=False, reason="no_rule", **where)


def check_domain(db: Session, peer_id: int, name: str, org_id: int | None = None) -> AccessCheckResult:
    """"Probar un acceso" towards a domain: only the addresses the leader's job stored for it in
    the resources of the device's organization (never resolves). Allowed when every stored IPv4
    address is; otherwise the result of the first blocked one (`blocked_ip`)."""
    from app.models.ip_group import IpGroup, IpGroupDomain
    from app.services.domain_service import _ordered

    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    if peer is None or (org_id is not None and peer.org_id != org_id):
        raise AccessError("Unknown device")
    rows = (db.query(IpGroupDomain).join(IpGroup, IpGroup.id == IpGroupDomain.ip_group_id)
            .filter(IpGroup.org_id == peer.org_id).all())
    exact = [d for d in rows if d.name == name and not d.wildcard]
    if not exact:
        under = any(d.wildcard and (name == d.name or name.endswith(d.name[1:])) for d in rows)
        return AccessCheckResult(allowed=False, reason="domain_wildcard" if under else "domain_unknown", domain=name)
    ips = _ordered({ip for d in exact for ip in d.ips})
    times = [d.resolved_at for d in exact if d.resolved_at is not None]
    resolved_at = max(times).replace(tzinfo=timezone.utc) if times else None
    about = {"domain": name, "resolved_ips": ips, "resolved_at": resolved_at}
    if not ips:
        return AccessCheckResult(allowed=False, reason="domain_unresolved", **about)
    v4 = [ip for ip in ips if ":" not in ip]
    if not v4:
        return AccessCheckResult(allowed=False, reason="domain_ipv6_only", **about)
    if not _firewall_enabled(db):
        # Everything passes the hub, but a device only gets routes to the domain addresses its
        # rules allow (and to its organization's networks).
        from app.services.policy_compiler import compile_client_allowed_ips
        routes = [ipaddress.ip_network(r, strict=False) for r in compile_client_allowed_ips(db, peer.id)]
        unrouted = next((ip for ip in v4 if not any(
            ipaddress.ip_address(ip) in r for r in routes if r.version == 4)), None)
        if unrouted is not None:
            return AccessCheckResult(allowed=False, reason="domain_no_route", blocked_ip=unrouted, **about)
    results = [(ip, check(db, peer_id, ip, org_id=org_id)) for ip in v4]
    blocked = next(((ip, r) for ip, r in results if not r.allowed), None)
    ip, result = blocked or results[0]
    return result.model_copy(update={**about, "blocked_ip": ip if blocked else None})


def _allowed_without_posture(db: Session, peer_id: int, ip: str) -> bool:
    access = compile_access(db, peer_id, ignore_posture_checks=True)
    addr = ipaddress.ip_address(ip)
    return any(addr in ipaddress.ip_network(c, strict=False) for c in access.full) \
        or any(rule.matches(ip) for rule in access.port_allow)


def _posture_blocks(access, ip: str, network_id: int | None) -> list[AccessVia]:
    """The posture checks that kept an allow covering ``ip`` from applying (one entry each)."""
    names = sorted({name for s in access.skipped if s.covers(ip, network_id) for name in s.checks})
    return [AccessVia(kind="posture_check", name=n) for n in names]
