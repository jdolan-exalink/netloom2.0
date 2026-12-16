"""
Policy Compiler v2
==================
Compiles groups/policies into a concrete list of allowed CIDRs for a given peer.

## New Model: Group-to-Group Policies

- **Peers without groups or explicit grants** → no access when firewall is enabled
- **Peers with groups** → can only reach what their group policies allow
- **Policies** define access between groups with direction control:
  - `outbound`: source group can reach dest group's networks
  - `inbound`: dest group can reach source group's networks
  - `both`: bidirectional access
- **Resource Policies**: source group → specific destinations (IPs/CIDRs, optionally a TCP/UDP port or port range)

Precedence (deny-first):
  1. deny_override     (peer_overrides action='deny') — always wins
  2. deny_user         (user_network_access action='deny') — user-level deny
  3. deny_group        (group_network_access action='deny') — group-level deny
  4. deny_policy       (policies action='deny') — policy-level deny (group or ip-group)
  5. allow_user        (user_network_access action='allow') — user-level allow
  6. allow_group       (group_network_access action='allow') — group-level allow
  7. allow_manual      (peer_overrides action='allow', peer_network_access) — peer-level allow
  8. allow_policy      (policies action='allow') — policy-level allow (group or ip-group)
  9. default deny     (no assignments means no access when firewall is enabled)
"""

import json
import logging
import ipaddress
from dataclasses import dataclass, field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.group import PeerGroupMember, Policy, GroupNetworkAccess
from app.models.peer import Peer, PeerNetworkAccess, PeerOverride
from app.models.network import Network
from app.models.server_config import ServerConfig
from app.models.user import UserNetworkAccess
from app.models.ip_group import IpGroup, IpGroupDomain, IpGroupEntry
from app.models.user_group import UserGroup

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PortRule:
    """A destination restricted to one TCP/UDP port or port range."""

    destination: str  # host (/32) or CIDR
    protocol: str  # 'tcp' or 'udp'
    port_start: int
    port_end: int

    @property
    def label(self) -> str:
        if self.port_start == self.port_end:
            ports = str(self.port_start)
        else:
            ports = f"{self.port_start}-{self.port_end}"
        return f"{self.destination} {self.protocol}/{ports}"

    def matches(self, ip: str) -> bool:
        try:
            return ipaddress.ip_address(ip) in ipaddress.ip_network(self.destination, strict=False)
        except ValueError:
            return False


@dataclass(frozen=True)
class SkippedAllow:
    """An allow rule that did not apply because the device fails some of its posture checks."""

    kind: str  # 'access' (group -> network cell) or 'policy'
    rule_id: int
    checks: tuple[str, ...]  # names of the checks the device fails
    network_ids: frozenset[int] = frozenset()
    destinations: frozenset[str] = frozenset()  # resource destinations (CIDRs)

    def covers(self, ip: str, network_id: int | None) -> bool:
        if network_id is not None and network_id in self.network_ids:
            return True
        try:
            addr = ipaddress.ip_address(ip)
            return any(addr in ipaddress.ip_network(d, strict=False) for d in self.destinations)
        except ValueError:
            return False


@dataclass
class AccessRules:
    """What a peer may reach: whole destinations and port-restricted ones."""

    full: set[str] = field(default_factory=set)
    port_allow: set[PortRule] = field(default_factory=set)
    # Allows left out by per-rule posture checks (explains "probar un acceso").
    skipped: list[SkippedAllow] = field(default_factory=list, compare=False)
    # Domain destinations (exact and `*.` wildcard) of the resources the peer is allowed to
    # reach: the device resolves them through the hub's DNS (dns_service.routes_for).
    domains: set[str] = field(default_factory=set, compare=False)

    @property
    def reachable(self) -> set[str]:
        """Destinations the peer can reach on at least one port."""
        return self.full | {rule.destination for rule in self.port_allow}

    @property
    def port_labels(self) -> list[str]:
        return sorted(rule.label for rule in self.port_allow)


def _normalize_destination(ip_address: str) -> str:
    """Hosts become /32, subnets keep their prefix (legacy rows have no prefix)."""
    try:
        if "/" not in ip_address:
            return f"{ipaddress.ip_network(ip_address, strict=False).network_address}/32"
        return str(ipaddress.ip_network(ip_address, strict=False))
    except ValueError:
        return ip_address


def _resource_destinations(db: Session, ip_group_id: int) -> list[tuple[str, str | None, int | None, int | None]]:
    """(destination, protocol, port_start, port_end) for every entry of a resource.

    Entries without a port expand to a full destination (protocol None).
    `both` expands to one rule per protocol.

    Domain destinations contribute the IPv4 addresses the leader's job stored for them, as /32
    (never a name, never resolved here; IPv6 is not applied: the hub firewall is IPv4 only).
    Wildcards have no stored addresses: they only route DNS.
    """
    rows: list[tuple[str, str | None, int | None, int | None]] = []
    for entry in db.query(IpGroupEntry).filter(IpGroupEntry.ip_group_id == ip_group_id).all():
        rows.append((_normalize_destination(entry.ip_address), entry.protocol, entry.port_start, entry.port_end))
    for domain in db.query(IpGroupDomain).filter(IpGroupDomain.ip_group_id == ip_group_id).all():
        for ip in domain.ipv4:
            rows.append((f"{ip}/32", domain.protocol, domain.port_start, domain.port_end))
    out: list[tuple[str, str | None, int | None, int | None]] = []
    for destination, protocol, port_start, port_end in rows:
        if port_start is None or port_end is None:
            out.append((destination, None, None, None))
            continue
        protocol = protocol or "tcp"
        protocols = ("tcp", "udp") if protocol == "both" else (protocol,)
        for proto in protocols:
            out.append((destination, proto, port_start, port_end))
    return out


def _inside_any(destination: str, ranges) -> bool:
    try:
        net = ipaddress.ip_network(destination, strict=False)
    except ValueError:
        return False
    return any(net.subnet_of(r) for r in ranges)


def _rule_checks(db: Session, table, column: str, ids) -> dict[int, list[tuple[int, str]]]:
    """rule id -> [(check id, check name)] for the posture checks the rules require."""
    if not ids:
        return {}
    from app.models.posture_check import PostureCheck
    col = table.c[column]
    rows = (db.query(col, PostureCheck.id, PostureCheck.name)
            .join(PostureCheck, PostureCheck.id == table.c.posture_check_id)
            .filter(col.in_(list(ids))).all())
    out: dict[int, list[tuple[int, str]]] = {}
    for rule_id, check_id, name in rows:
        out.setdefault(rule_id, []).append((check_id, name))
    return out


def _failing_names(peer, checks: list[tuple[int, str]], ignore: bool = False) -> tuple[str, ...]:
    """Names of the required checks the device fails (none if posture does not apply to it)."""
    from app.services import posture_service
    if ignore or not checks or peer is None:
        return ()
    failed = set(posture_service.failed_checks(peer, [cid for cid, _ in checks]))
    return tuple(sorted(name for cid, name in checks if cid in failed))


def compile_access(db: Session, peer_id: int, force_policies: bool = False,
                   ignore_posture_checks: bool = False, quiet: bool = False) -> AccessRules:
    """
    Return the concrete firewall rules for a peer: destinations open on every
    port plus the port-restricted rules coming from resources.

    When firewall is DISABLED (default), every network is open for everyone.
    When firewall is ENABLED, applies group policies (deny-first precedence).
    Only policies with enabled=True are evaluated.

    force_policies: when True, ignores firewall_enabled and always applies policies
    ignore_posture_checks: as if the device passed every per-rule posture check (to explain a
    decision in "probar un acceso"; never for enforcement)
    quiet: no per-peer log lines (routing and DNS of domain destinations compile again)
    """
    log = logger.debug if quiet else logger.info
    warn = logger.debug if quiet else logger.warning
    # Step 0: Check global firewall switch — when OFF, allow everything
    # But allow force_policies to override this
    config = db.query(ServerConfig).first()
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    peer_org = peer.org_id if peer is not None else None
    from app.services import posture_service, session_expiry_service
    if peer is not None and session_expiry_service.expired(config, peer):
        # Session expired: nothing at all (not even remediation) until the person signs in again.
        return AccessRules(full=set())
    if peer is not None and posture_service.quarantined(config, peer):
        # Device posture quarantine: only the remediation networks, firewall on or off.
        return AccessRules(full=posture_service.quarantine_cidrs(db, peer, config))
    if config is not None and not config.firewall_enabled and not force_policies:
        # Multitenancy: only the networks of the device's own organization are listed.
        all_networks = db.query(Network).filter(Network.org_id == peer_org).all() if peer is not None else []
        cidrs = sorted({n.subnet for n in all_networks})
        logger.info(f"Peer {peer_id}: firewall disabled — ALLOW-ALL, CIDRs: {cidrs}")
        return AccessRules(full=set(cidrs))

    # Step 1: Collect the peer's group IDs
    memberships = db.query(PeerGroupMember).filter(
        PeerGroupMember.peer_id == peer_id
    ).all()
    group_ids = [m.group_id for m in memberships]
    if peer and peer.user_id:
        group_ids = sorted(set(group_ids) | {row[0] for row in db.query(UserGroup.group_id).filter(
            UserGroup.user_id == peer.user_id).all()})
    if group_ids:
        # Multitenancy: groups of another organization never count (docs/MULTITENANT.md).
        from app.models.group import PeerGroup
        group_ids = sorted(row[0] for row in db.query(PeerGroup.id).filter(
            PeerGroup.id.in_(group_ids), PeerGroup.org_id == peer_org).all())

    # Step 2: Collect peer-level overrides (always win)
    overrides = db.query(PeerOverride).filter(PeerOverride.peer_id == peer_id).all()
    direct_allow_networks = {
        row[0]
        for row in db.query(PeerNetworkAccess.network_id).filter(
            PeerNetworkAccess.peer_id == peer_id
        ).all()
    }
    override_allow_networks: set[int] = set()
    override_deny_networks: set[int] = set()

    for o in overrides:
        if o.action == "allow":
            override_allow_networks.add(o.network_id)
        elif o.action == "deny":
            override_deny_networks.add(o.network_id)

    # Step 2b: Collect user-level network assignments (if peer belongs to a user)
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    user_allow_networks: set[int] = set()
    user_deny_networks: set[int] = set()
    if peer and peer.user_id:
        user_assignments = db.query(UserNetworkAccess).filter(
            UserNetworkAccess.user_id == peer.user_id
        ).all()
        for ua in user_assignments:
            if ua.action == "allow":
                user_allow_networks.add(ua.network_id)
            elif ua.action == "deny":
                user_deny_networks.add(ua.network_id)

    # Step 2c: Collect group-level network assignments
    from app.models.posture_check import group_network_access_posture_checks, policy_posture_checks
    skipped: list[SkippedAllow] = []
    group_allow_networks: set[int] = set()
    group_deny_networks: set[int] = set()
    if group_ids:
        group_assignments = db.query(GroupNetworkAccess).filter(
            GroupNetworkAccess.group_id.in_(group_ids)
        ).all()
        cell_checks = _rule_checks(db, group_network_access_posture_checks, "access_id",
                                   [ga.id for ga in group_assignments if ga.action == "allow"])
        for ga in group_assignments:
            if ga.action == "allow":
                failing = _failing_names(peer, cell_checks.get(ga.id, []), ignore_posture_checks)
                if failing:
                    # Per-rule posture: this allow only applies to devices that pass its checks.
                    skipped.append(SkippedAllow("access", ga.id, failing, network_ids=frozenset({ga.network_id})))
                    continue
                group_allow_networks.add(ga.network_id)
            elif ga.action == "deny":
                group_deny_networks.add(ga.network_id)

    # Step 3: If peer has NO groups, NO user assignments, NO group assignments, and NO overrides → allow all networks
    if (
        not group_ids
        and not direct_allow_networks
        and not override_allow_networks
        and not override_deny_networks
        and not user_allow_networks
        and not user_deny_networks
        and not group_allow_networks
        and not group_deny_networks
    ):
        logger.info(f"Peer {peer_id}: no access assignments — deny by default")
        return AccessRules()

    # Step 4: Collect group-level policies
    allowed_network_ids: set[int] = set(direct_allow_networks)
    blocked_network_ids: set[int] = set()
    allowed_full: set[str] = set()
    blocked_full: set[str] = set()
    allowed_port_rules: set[PortRule] = set()
    domain_resources_allowed: set[int] = set()
    domain_resources_denied: set[int] = set()

    policy_checks: dict[int, list[tuple[int, str]]] = {}

    def posture_skips(policy: Policy, network_ids=frozenset(), destinations=frozenset()) -> bool:
        """True (and recorded) when an allow policy does not apply: the device fails its checks."""
        if policy.action != "allow":
            return False
        failing = _failing_names(peer, policy_checks.get(policy.id, []), ignore_posture_checks)
        if failing:
            skipped.append(SkippedAllow("policy", policy.id, failing, network_ids=frozenset(network_ids),
                                        destinations=frozenset(destinations)))
        return bool(failing)

    def collect_resource_policy(policy: Policy) -> None:
        """A group -> resource rule: full IPs open everything, ports restrict."""
        resource = db.get(IpGroup, policy.dest_ip_group_id)
        if resource is None or resource.org_id != peer_org:
            return  # multitenancy: another organization's resource never opens anything
        entries = _resource_destinations(db, policy.dest_ip_group_id)
        if posture_skips(policy, destinations={d for d, _, _, _ in entries}):
            return
        (domain_resources_allowed if policy.action == "allow" else domain_resources_denied).add(resource.id)
        for destination, protocol, port_start, port_end in entries:
            if policy.action == "allow":
                if protocol is None:
                    allowed_full.add(destination)
                else:
                    allowed_port_rules.add(PortRule(destination, protocol, port_start, port_end))
            else:
                # A deny blocks the destination on every port.
                blocked_full.add(destination)

    if group_ids:
        # Outbound policies: peer's group can reach dest group's networks
        outbound_policies = db.query(Policy).filter(
            Policy.source_group_id.in_(group_ids),
            Policy.direction.in_(["outbound", "both"]),
            Policy.enabled == True,
        ).all()

        # Inbound policies: dest group can reach peer's group's networks
        inbound_policies = db.query(Policy).filter(
            Policy.dest_group_id.in_(group_ids),
            Policy.direction.in_(["inbound", "both"]),
            Policy.enabled == True,
        ).all()
        policy_checks.update(_rule_checks(db, policy_posture_checks, "policy_id",
                                          {p.id for p in outbound_policies + inbound_policies if p.action == "allow"}))

        for p in outbound_policies:
            if p.dest_ip_group_id:
                collect_resource_policy(p)
            elif p.dest_group_id:
                dest_member_networks = _get_group_networks(db, p.dest_group_id)
                if posture_skips(p, network_ids=dest_member_networks):
                    continue
                if p.action == "allow":
                    allowed_network_ids.update(dest_member_networks)
                elif p.action == "deny":
                    blocked_network_ids.update(dest_member_networks)
        
        for p in inbound_policies:
            if p.dest_ip_group_id:
                collect_resource_policy(p)
            elif p.dest_group_id:
                source_member_networks = _get_group_networks(db, p.source_group_id)
                if posture_skips(p, network_ids=source_member_networks):
                    continue
                if p.action == "allow":
                    allowed_network_ids.update(source_member_networks)
                elif p.action == "deny":
                    blocked_network_ids.update(source_member_networks)

    # Step 5: Apply precedence (deny-first)
    # Precedence: deny_user > deny_group > deny_policy > allow_user > allow_group > allow_policy > allow_manual
    manual_allow_networks = direct_allow_networks | override_allow_networks
    
    # Start with all network IDs that appear anywhere
    all_network_ids = (
        allowed_network_ids 
        | blocked_network_ids 
        | manual_allow_networks 
        | override_deny_networks
        | user_allow_networks
        | user_deny_networks
        | group_allow_networks
        | group_deny_networks
    )
    
    final_network_ids: set[int] = set()
    for network_id in all_network_ids:
        # Highest priority: explicit denies
        if network_id in override_deny_networks:
            continue  # peer-level deny always wins
        if network_id in user_deny_networks:
            continue  # user-level deny wins
        if network_id in group_deny_networks:
            continue  # group-level deny wins
        if network_id in blocked_network_ids:
            continue  # policy-level deny
        
        # Explicit allows (in precedence order)
        if network_id in user_allow_networks:
            final_network_ids.add(network_id)  # user-level allow
            continue
        if network_id in group_allow_networks:
            final_network_ids.add(network_id)  # group-level allow
            continue
        if network_id in manual_allow_networks:
            final_network_ids.add(network_id)  # peer-level manual allow
            continue
        if network_id in allowed_network_ids:
            final_network_ids.add(network_id)  # policy-level allow

    # Multitenancy: a network of another organization is never reachable, whatever row points at it.
    if final_network_ids:
        final_network_ids &= {row[0] for row in db.query(Network.id).filter(
            Network.id.in_(final_network_ids), Network.org_id == peer_org).all()}

    # Resolve network IDs to CIDRs
    final_cidrs: set[str] = set()
    if final_network_ids:
        networks = db.query(Network).filter(Network.id.in_(final_network_ids)).all()
        final_cidrs.update(n.subnet for n in networks)

    # Apply denies by address range, including /32 exceptions inside broader allows.
    denied_network_ids = override_deny_networks | user_deny_networks | group_deny_networks | blocked_network_ids
    denied_ranges = [ipaddress.ip_network(n.subnet) for n in db.query(Network).filter(Network.id.in_(denied_network_ids)).all()]
    for ip in allowed_full:
        if ip not in blocked_full and not _inside_any(ip, denied_ranges):
            final_cidrs.add(ip)
    for blocked in blocked_full:
        block = ipaddress.ip_network(blocked)
        remaining = set()
        for cidr in final_cidrs:
            net = ipaddress.ip_network(cidr)
            if not net.overlaps(block):
                remaining.add(cidr)
            elif block.subnet_of(net):
                remaining.update(str(part) for part in net.address_exclude(block))
        final_cidrs = remaining

    # Port rules survive only where their destination is still reachable.
    blocked_ranges = [ipaddress.ip_network(b, strict=False) for b in blocked_full]
    port_allow = {
        rule for rule in allowed_port_rules
        if not _inside_any(rule.destination, denied_ranges)
        and not _inside_any(rule.destination, blocked_ranges)
    }

    # Multitenancy: carve other organizations' devices and networks out of every destination
    # (a resource may name any address, e.g. the whole tunnel subnet shared on wg0).
    foreign = _foreign_ranges(db, peer_org)
    if foreign:
        final_cidrs = _carve(final_cidrs, foreign)
        port_allow = {
            PortRule(dst, rule.protocol, rule.port_start, rule.port_end)
            for rule in port_allow
            for dst in _carve({rule.destination}, foreign)
        }

    # Domain names a device resolves through the hub: allowed resources a rule does not also deny.
    allowed_domains: set[str] = set()
    if domain_resources_allowed - domain_resources_denied:
        allowed_domains = {name for (name,) in db.query(IpGroupDomain.name).filter(
            IpGroupDomain.ip_group_id.in_(domain_resources_allowed - domain_resources_denied)).all()}

    if not final_network_ids and not allowed_full and not port_allow:
        peer = db.query(Peer).filter(Peer.id == peer_id).first()
        peer_name = peer.name if peer else f"peer-{peer_id}"
        warn(f"Peer {peer_name} ({peer_id}): BLOCKED - no networks allowed (groups: {group_ids})")
        return AccessRules(skipped=skipped, domains=allowed_domains)

    cidrs = sorted(final_cidrs)
    
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    peer_name = peer.name if peer else f"peer-{peer_id}"
    
    log(f"Peer {peer_name} ({peer_id}): ALLOWED networks: {cidrs}")
    if port_allow:
        log(f"Peer {peer_name} ({peer_id}): ALLOWED ports: {sorted(rule.label for rule in port_allow)}")
    if blocked_network_ids and not quiet:
        blocked_nets = db.query(Network).filter(Network.id.in_(blocked_network_ids)).all()
        warn(f"Peer {peer_name} ({peer_id}): BLOCKED networks: {[(n.name, n.subnet) for n in blocked_nets]}")
    if blocked_full:
        warn(f"Peer {peer_name} ({peer_id}): BLOCKED destinations: {blocked_full}")
    
    return AccessRules(full=set(cidrs), port_allow=port_allow, skipped=skipped, domains=allowed_domains)


def _foreign_ranges(db: Session, org_id: int | None) -> list:
    """Tunnel addresses and networks that belong to other organizations."""
    if org_id is None:
        return []
    out = []
    for (ip,) in db.query(Peer.assigned_ip).filter(Peer.org_id != org_id).all():
        try:
            out.append(ipaddress.ip_network(ip, strict=False))
        except ValueError:
            pass
    for (subnet,) in db.query(Network.subnet).filter(Network.org_id != org_id).all():
        try:
            out.append(ipaddress.ip_network(subnet, strict=False))
        except ValueError:
            pass
    return out


def _carve(cidrs: set[str], foreign: list) -> set[str]:
    """`cidrs` minus every foreign range (a destination inside one disappears, a wider one is split)."""
    remaining = set()
    for cidr in cidrs:
        try:
            parts = [ipaddress.ip_network(cidr, strict=False)]
        except ValueError:
            remaining.add(cidr)
            continue
        for block in foreign:
            if block.version != parts[0].version:
                continue
            nxt = []
            for net in parts:
                if not net.overlaps(block):
                    nxt.append(net)
                elif block.subnet_of(net) and block != net:
                    nxt.extend(net.address_exclude(block))
                # else: net is inside the foreign block, dropped
            parts = nxt
        remaining.update(str(p) for p in parts)
    return remaining


def compile_allowed_cidrs(db: Session, peer_id: int, force_policies: bool = False) -> list[str]:
    """Destinations this peer may reach on every port (ports live in compile_access)."""
    return sorted(compile_access(db, peer_id, force_policies=force_policies).full)


def _get_group_networks(db: Session, group_id: int) -> set[int]:
    """Get networks owned by the group's members. Unowned LANs need explicit grants."""
    member_peer_ids = db.query(PeerGroupMember.peer_id).filter(
        PeerGroupMember.group_id == group_id
    ).all()
    member_peer_ids = [row[0] for row in member_peer_ids]
    
    network_ids: set[int] = set()
    
    if member_peer_ids:
        owned = db.query(Network.id).filter(
            Network.peer_id.in_(member_peer_ids)
        ).all()
        network_ids.update(row[0] for row in owned)
    
    return network_ids


def compile_peer_routes(db: Session, peer_id: int) -> list[str]:
    """
    Return routes to all other branch-office peers' networks.
    Policy enforcement is done server-side via iptables, so the client
    config always receives the full set of routes.
    """
    me = db.query(Peer).filter(Peer.id == peer_id).first()
    branch_peers = db.query(Peer).filter(
        Peer.peer_type == "branch_office",
        Peer.is_enabled == True,
        Peer.id != peer_id,
        Peer.org_id == (me.org_id if me is not None else -1),  # multitenancy: own organization only
    ).all()

    routes: set[str] = set()
    for branch in branch_peers:
        vpn_ip = branch.assigned_ip.split("/")[0]
        routes.add(f"{vpn_ip}/32")
        if branch.remote_subnets:
            try:
                subnets = json.loads(branch.remote_subnets)
                for subnet in subnets:
                    routes.add(subnet)
            except (json.JSONDecodeError, TypeError):
                pass

    return sorted(routes)


_UNSET = object()


def compile_client_allowed_ips(db: Session, peer_id: int, force_split: bool = False, access=_UNSET) -> list[str]:
    """
    Compile AllowedIPs for a client config.
    If tunnel_mode is 'full', returns all networks (0.0.0.0/0, ::/0).
    Split tunnels receive transport routes; authorization is enforced by the hub.
    Never route a branch's own LAN back into its tunnel.
    force_split: ignore tunnel_mode 'full' (routers managed over SSH never get a
    default route through the tunnel; it would cut their own uplink).
    access: domain_access(db, peer) when the caller already has it (/config shares it with DNS).
    """
    from app.models.peer import Peer
    
    peer = db.query(Peer).filter(Peer.id == peer_id).first()
    if not peer:
        return []
    from app.services import posture_service
    # Device posture quarantine: routes only to the remediation networks, never the default
    # route, so the device keeps its own internet to update itself.
    posture_cfg = db.query(ServerConfig).first()
    from app.services import session_expiry_service
    if session_expiry_service.expired(posture_cfg, peer):
        return []  # session expired: no routes at all until the person signs in again
    quarantine = posture_service.quarantined(posture_cfg, peer)

    # Full tunnel: allow everything
    if peer.tunnel_mode == "full" and not force_split and not quarantine:
        return ["0.0.0.0/0", "::/0"]
    
    # A site's own LANs, also the ones it backs up (route failover): both sites of a pair sit on
    # that LAN, and a tunnel route to it would hijack their connected route.
    owned = {n.subnet for n in db.query(Network).filter(or_(
        Network.peer_id == peer_id, Network.backup_peer_id == peer_id, Network.failover_from_peer_id == peer_id)).all()}
    if peer.remote_subnets:
        owned.update(json.loads(peer.remote_subnets))
    # Multitenancy: only routes to the LANs of the device's own organization.
    networks = db.query(Network).filter(Network.org_id == peer.org_id).all()
    from app.models.overlay import Overlay
    overlays = {o.id: o for o in db.query(Overlay).all()}
    if overlays:
        # Multi-network: LANs behind a site of another overlay are only routed when that
        # overlay is reachable from this one (never between two extra overlays).
        from app.services.overlay_service import can_reach
        owners = {p.id: p.overlay_id for p in db.query(Peer).filter(Peer.id.in_(
            {n.peer_id for n in networks if n.peer_id is not None})).all()}
        networks = [n for n in networks if n.peer_id is None
                    or can_reach(peer.overlay_id, owners.get(n.peer_id), overlays)]
    subnets = {n.subnet for n in networks}
    if quarantine:
        subnets = (subnets & posture_service.remediation_cidrs(db, peer.org_id)) | posture_service.dns_cidrs(peer, posture_cfg)
    allowed_cidrs = sorted(subnets - owned)
    
    # Always include VPN subnet
    from app.config import settings
    cfg = db.query(ServerConfig).first()
    vpn_subnet = str(ipaddress.ip_network(cfg.address, strict=False)) if cfg else settings.subnet
    if peer.overlay_id is not None and peer.overlay_id in overlays:
        overlay = overlays[peer.overlay_id]
        default_subnet = vpn_subnet
        vpn_subnet = str(ipaddress.ip_network(overlay.subnet, strict=False))
        if not overlay.isolated and default_subnet not in allowed_cidrs:
            allowed_cidrs.append(default_subnet)
    elif overlays:
        # Default-overlay peers reach the tunnel subnets of non-isolated overlays.
        for overlay in overlays.values():
            subnet = str(ipaddress.ip_network(overlay.subnet, strict=False))
            if not overlay.isolated and subnet not in allowed_cidrs:
                allowed_cidrs.append(subnet)
    if vpn_subnet not in allowed_cidrs:
        allowed_cidrs.append(vpn_subnet)

    if not quarantine:
        # Domain destinations: their hosts may lie outside every network of the organization.
        covered = []
        for c in set(allowed_cidrs) | owned:
            try:
                covered.append(ipaddress.ip_network(c, strict=False))
            except ValueError:
                pass
        for host in domain_hosts(db, peer, access):
            net = ipaddress.ip_network(host)
            if not any(net.version == c.version and net.subnet_of(c) for c in covered):
                allowed_cidrs.append(host)

    return sorted(allowed_cidrs)


def _domain_rules_exist(db: Session, org_id: int | None, resolved_only: bool) -> bool:
    """Cheap guard (one query): does an enabled rule of the organization point at a resource with
    domain destinations (that have stored addresses)? If not, nothing about domains to compile."""
    from app.models.group import Policy as _Policy
    q = (db.query(IpGroupDomain.id).join(IpGroup, IpGroup.id == IpGroupDomain.ip_group_id)
         .join(_Policy, _Policy.dest_ip_group_id == IpGroup.id)
         .filter(IpGroup.org_id == org_id, _Policy.enabled == True))  # noqa: E712
    if resolved_only:
        q = q.filter(IpGroupDomain.resolved_ips != "[]")
    return q.first() is not None


def domain_access(db: Session, peer, resolved_only: bool = False) -> AccessRules | None:
    """What the peer's rules give it, for routing and DNS of domain destinations: the rules count
    with the hub firewall off too (force_policies), like they decide everything else then.
    None when no rule points at a resource with domains (nothing to compile). Compile it once per
    device and pass it to compile_client_allowed_ips and dns_service.routes_for."""
    if peer is None or not _domain_rules_exist(db, peer.org_id, resolved_only):
        return None
    return compile_access(db, peer.id, force_policies=True, quiet=True)


def domain_hosts(db: Session, peer, access=_UNSET) -> list[str]:
    """/32 of the stored domain addresses this peer may reach (see client AllowedIPs). Never the
    hub, its endpoint, the VPN subnets or other addresses no domain may open."""
    if access is _UNSET:
        access = domain_access(db, peer, resolved_only=True)
    if access is None or peer is None:
        return []
    rows = (db.query(IpGroupDomain).join(IpGroup, IpGroup.id == IpGroupDomain.ip_group_id)
            .filter(IpGroup.org_id == peer.org_id, IpGroupDomain.resolved_ips != "[]").all())
    reachable = access.reachable
    candidates = {ip for domain in rows for ip in domain.ipv4 if f"{ip}/32" in reachable}
    if not candidates:
        return []
    from app.services.domain_service import guard_for, is_screened_out
    guard = guard_for(db)  # the endpoint's literal address too: a route to it would cut the tunnel
    return sorted(f"{ip}/32" for ip in candidates if not is_screened_out(ip, guard))


def _remove_redundant_cidrs(cidrs: set[str]) -> set[str]:
    """Remove CIDRs that are already contained within larger CIDRs."""
    networks = []
    for cidr in cidrs:
        try:
            networks.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            pass
    
    networks.sort(key=lambda n: n.prefixlen)
    
    result = set()
    for net in networks:
        is_redundant = False
        for existing in result:
            if net.subnet_of(existing):
                is_redundant = True
                break
        
        if not is_redundant:
            result.add(net)
    
    return {str(net) for net in result}


def _cidr_overlaps_with_allowed(cidr: str, allowed_cidrs: set[str]) -> bool:
    """Check if a CIDR overlaps with any of the allowed CIDRs."""
    if not allowed_cidrs:
        return False
    
    try:
        target = ipaddress.ip_network(cidr, strict=False)
        for allowed in allowed_cidrs:
            allowed_net = ipaddress.ip_network(allowed, strict=False)
            if target.overlaps(allowed_net):
                return True
    except ValueError:
        return cidr in allowed_cidrs
    
    return False


def compile_override_summary(db: Session, peer_id: int) -> dict:
    """
    Return a summary of a peer's permissions:
    - group_policies: list of policy-derived access entries
    - overrides: list of peer-level override entries
    - final_cidrs: the final allowed CIDRs after compilation
    """
    from app.models.group import PeerGroupMember
    from app.models.network import Network
    
    # Get peer's groups
    memberships = db.query(PeerGroupMember).filter(
        PeerGroupMember.peer_id == peer_id
    ).all()
    group_ids = [m.group_id for m in memberships]
    
    # Get group policies
    group_policies = []
    if group_ids:
        from app.models.group import Policy
        policies = db.query(Policy).filter(
            (Policy.source_group_id.in_(group_ids)) |
            (Policy.dest_group_id.in_(group_ids))
        ).all()
        for p in policies:
            source_group = db.query(PeerGroupMember).filter(
                PeerGroupMember.group_id == p.source_group_id
            ).first()
            dest_group = db.query(PeerGroupMember).filter(
                PeerGroupMember.group_id == p.dest_group_id
            ).first()
            group_policies.append({
                "source_group_id": p.source_group_id,
                "dest_group_id": p.dest_group_id,
                "action": p.action,
                "direction": p.direction,
            })
    
    # Get peer overrides
    overrides = db.query(PeerOverride).filter(PeerOverride.peer_id == peer_id).all()
    override_list = []
    for o in overrides:
        network = db.query(Network).filter(Network.id == o.network_id).first()
        override_list.append({
            "network_id": o.network_id,
            "network_name": network.name if network else f"network-{o.network_id}",
            "subnet": network.subnet if network else "unknown",
            "action": o.action,
        })
    
    # Get final CIDRs
    final_cidrs = compile_allowed_cidrs(db, peer_id)
    
    return {
        "group_policies": group_policies,
        "overrides": override_list,
        "final_cidrs": final_cidrs,
    }
