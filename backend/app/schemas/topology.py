from typing import Literal

from pydantic import BaseModel


class TopologyServer(BaseModel):
    endpoint: str
    address: str
    firewall_enabled: bool


class TopologySite(BaseModel):
    id: int
    name: str
    is_enabled: bool
    online: bool
    last_handshake: int
    network_ids: list[int]


class TopologyNetwork(BaseModel):
    id: int
    name: str
    subnet: str
    site_id: int | None


class TopologyDevice(BaseModel):
    id: int
    name: str
    owner: str | None
    device_type: str | None
    assigned_ip: str
    is_enabled: bool
    online: bool
    last_handshake: int
    config_state: Literal["applied", "pending", "error"]
    group_ids: list[int]
    reach: list[int]


class TopologyGroup(BaseModel):
    id: int
    name: str
    device_ids: list[int]
    reach: list[int]


class TopologyMeshLink(BaseModel):
    a: int
    b: int
    state: Literal["direct", "relayed"]


class TopologyMesh(BaseModel):
    enabled: bool = False
    links: list[TopologyMeshLink] = []


class Topology(BaseModel):
    server: TopologyServer
    sites: list[TopologySite]
    networks: list[TopologyNetwork]
    devices: list[TopologyDevice]
    groups: list[TopologyGroup]
    mesh: TopologyMesh = TopologyMesh()
