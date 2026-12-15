from typing import Literal

from pydantic import BaseModel, Field


class MeshCandidatesRequest(BaseModel):
    peer_id: int
    listen_port: int = Field(..., ge=1, le=65535)
    local_endpoints: list[str] = Field(default_factory=list, max_length=8)
    # The agent enforces `inbound` with a local firewall (nftables). Older agents omit it.
    firewall: bool = False
    # From the agent's STUN check: cone (direct links can work), symmetric, blocked (no UDP), unknown.
    nat_type: Literal["cone", "symmetric", "blocked", "unknown"] = "unknown"


class InboundRule(BaseModel):
    protocol: str
    port_start: int
    port_end: int


class Inbound(BaseModel):
    """What this peer may open on the device receiving the list."""
    all: bool
    rules: list[InboundRule] = []


class MeshPeerOut(BaseModel):
    peer_id: int
    name: str
    public_key: str
    tunnel_ip: str
    endpoints: list[str]
    persistent_keepalive: int
    inbound: Inbound = Inbound(all=True)
    preshared_key: str | None = None  # post-quantum: both ends declared "psk"


class MeshResponse(BaseModel):
    enabled: bool
    peers: list[MeshPeerOut]


class MeshStatusRequest(BaseModel):
    peer_id: int
    direct: list[int] = Field(default_factory=list, max_length=500)
    relayed: list[int] = Field(default_factory=list, max_length=500)
