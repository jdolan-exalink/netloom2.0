from typing import Literal

from pydantic import BaseModel

CellAction = Literal["allow", "deny"]


class AccessGroup(BaseModel):
    id: int
    name: str
    device_count: int


class AccessNetwork(BaseModel):
    id: int
    name: str
    subnet: str
    site_name: str | None


class AccessCell(BaseModel):
    group_id: int
    network_id: int
    action: CellAction


class AccessMatrix(BaseModel):
    firewall_enabled: bool
    groups: list[AccessGroup]
    networks: list[AccessNetwork]
    cells: list[AccessCell]


class AccessChange(BaseModel):
    group_id: int
    network_id: int
    action: Literal["allow", "deny", "none"]


class AccessChanges(BaseModel):
    changes: list[AccessChange]


class AccessCheckRequest(BaseModel):
    peer_id: int
    ip: str


class AccessVia(BaseModel):
    """Where a decision comes from; the UI translates it."""
    kind: Literal["group", "user", "override", "direct", "ip_rule", "policy"]
    name: str | None = None


class AccessCheckResult(BaseModel):
    allowed: bool
    reason: Literal["firewall_off", "allowed", "denied", "no_rule", "no_network", "disabled"]
    network_id: int | None = None
    network_name: str | None = None
    via: list[AccessVia] = []
    # When access is limited to specific ports, e.g. ["192.168.70.4 tcp/5432"].
    ports: list[str] = []
