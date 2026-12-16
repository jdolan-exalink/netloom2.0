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
    ip: str


class AccessVia(BaseModel):
    """Where a decision comes from; the UI translates it."""
    kind: Literal["group", "user", "override", "direct", "ip_rule", "policy", "posture_check"]
    name: str | None = None


class AccessCheckResult(BaseModel):
    allowed: bool
    # posture: an allow covered the address but the device fails its posture checks (via names them)
    reason: Literal["firewall_off", "allowed", "denied", "no_rule", "no_network", "disabled", "posture"]
    network_id: int | None = None
    network_name: str | None = None
    via: list[AccessVia] = []
    # When access is limited to specific ports, e.g. ["192.168.70.4 tcp/5432"].
    ports: list[str] = []
