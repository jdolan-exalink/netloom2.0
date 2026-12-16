from datetime import datetime
from typing import Literal

from pydantic import BaseModel

CellAction = Literal["allow", "deny"]


class AccessGroup(BaseModel):
    id: int
    name: str
    device_count: int
    org_id: int = 1


class AccessNetwork(BaseModel):
    id: int
    name: str
    subnet: str
    site_name: str | None


class AccessCell(BaseModel):
    group_id: int
    network_id: int
    action: CellAction
    posture_check_ids: list[int] = []  # allow only: the device must pass every one


class AccessMatrix(BaseModel):
    firewall_enabled: bool
    groups: list[AccessGroup]
    networks: list[AccessNetwork]
    cells: list[AccessCell]


class AccessChange(BaseModel):
    group_id: int
    network_id: int
    action: Literal["allow", "deny", "none"]
    # None: keep the cell's checks (a deny drops them); a list replaces them (allow only).
    posture_check_ids: list[int] | None = None


class AccessChanges(BaseModel):
    changes: list[AccessChange]


class AccessCheckRequest(BaseModel):
    peer_id: int
    ip: str  # an IP address or a domain of a resource (docs/DESTINOS-DOMINIO.md)


class AccessVia(BaseModel):
    """Where a decision comes from; the UI translates it."""
    kind: Literal["group", "user", "override", "direct", "ip_rule", "policy", "posture_check"]
    name: str | None = None


class AccessCheckResult(BaseModel):
    allowed: bool
    # posture: an allow covered the address but the device fails its posture checks (via names them)
    # domain_*: the destination was a domain that could not be checked from stored data
    # (unknown in the resources, not resolved yet, only a wildcard covers it, only IPv6), or the
    # firewall is off but the device gets no route to it (routes to domains follow the rules).
    reason: Literal["firewall_off", "allowed", "denied", "no_rule", "no_network", "disabled", "posture",
                    "domain_unknown", "domain_unresolved", "domain_wildcard", "domain_ipv6_only",
                    "domain_no_route"]
    network_id: int | None = None
    network_name: str | None = None
    via: list[AccessVia] = []
    # When access is limited to specific ports, e.g. ["192.168.70.4 tcp/5432"].
    ports: list[str] = []
    # A domain destination: its stored addresses (never resolved for the check) and, when one of
    # them is blocked, which (the rest of the result explains that one).
    domain: str | None = None
    resolved_ips: list[str] = []
    resolved_at: datetime | None = None
    blocked_ip: str | None = None
