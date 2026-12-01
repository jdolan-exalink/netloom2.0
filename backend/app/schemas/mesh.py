from pydantic import BaseModel, Field


class MeshCandidatesRequest(BaseModel):
    peer_id: int
    listen_port: int = Field(..., ge=1, le=65535)
    local_endpoints: list[str] = Field(default_factory=list, max_length=8)


class MeshPeerOut(BaseModel):
    peer_id: int
    name: str
    public_key: str
    tunnel_ip: str
    endpoints: list[str]
    persistent_keepalive: int


class MeshResponse(BaseModel):
    enabled: bool
    peers: list[MeshPeerOut]


class MeshStatusRequest(BaseModel):
    peer_id: int
    direct: list[int] = Field(default_factory=list, max_length=500)
    relayed: list[int] = Field(default_factory=list, max_length=500)
