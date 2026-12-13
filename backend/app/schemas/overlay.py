from pydantic import BaseModel, Field, field_validator

from app.schemas.peer import _utc_iso


def _clean_dns(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None
    if any(c in v for c in "\n\r") or len(v) > 200:
        raise ValueError("DNS inválido")
    return v


def _clean_endpoint(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not v:
        return None
    import re
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,253}", v):
        raise ValueError("Endpoint inválido: usá un nombre de host o una IP, sin puerto")
    return v


class OverlayCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    subnet: str
    interface_name: str | None = None  # auto: next free wgN
    listen_port: int | None = Field(None, ge=1, le=65535)  # auto: 51821 upward
    mtu: int | None = Field(1420, ge=1280, le=9000)
    dns: str | None = None
    endpoint: str | None = None
    enabled: bool = True
    isolated: bool = True
    description: str | None = Field(None, max_length=500)
    org_id: int | None = None  # organization that owns it (superadmin; default: the active one)

    _dns = field_validator("dns")(classmethod(lambda cls, v: _clean_dns(v)))
    _endpoint = field_validator("endpoint")(classmethod(lambda cls, v: _clean_endpoint(v)))


class OverlayUpdate(BaseModel):
    """The subnet and the interface are fixed after creation."""

    name: str | None = Field(None, min_length=1, max_length=64)
    listen_port: int | None = Field(None, ge=1, le=65535)
    mtu: int | None = Field(None, ge=1280, le=9000)
    dns: str | None = None
    endpoint: str | None = None
    enabled: bool | None = None
    isolated: bool | None = None
    description: str | None = Field(None, max_length=500)

    _dns = field_validator("dns")(classmethod(lambda cls, v: _clean_dns(v)))
    _endpoint = field_validator("endpoint")(classmethod(lambda cls, v: _clean_endpoint(v)))


class OverlayResponse(BaseModel):
    id: int
    org_id: int = 1
    name: str
    interface_name: str
    subnet: str
    address: str
    listen_port: int
    public_key: str
    mtu: int | None
    dns: str | None
    endpoint: str | None
    effective_endpoint: str
    enabled: bool
    isolated: bool
    description: str | None
    peer_count: int = 0
    is_up: bool | None = None
    created_at: str | None
    updated_at: str | None

    @classmethod
    def build(cls, overlay, *, peer_count: int = 0, default_endpoint: str = "", is_up: bool | None = None):
        return cls(
            id=overlay.id, org_id=overlay.org_id, name=overlay.name, interface_name=overlay.interface_name, subnet=overlay.subnet,
            address=overlay.address, listen_port=overlay.listen_port, public_key=overlay.public_key,
            mtu=overlay.mtu, dns=overlay.dns, endpoint=overlay.endpoint,
            effective_endpoint=overlay.endpoint or default_endpoint, enabled=overlay.enabled,
            isolated=overlay.isolated, description=overlay.description, peer_count=peer_count, is_up=is_up,
            created_at=_utc_iso(overlay.created_at), updated_at=_utc_iso(overlay.updated_at),
        )


class DefaultOverlay(BaseModel):
    """The implicit default network (server_config, wg0), listed for context."""

    name: str
    interface_name: str
    subnet: str
    address: str
    listen_port: int
    endpoint: str
    peer_count: int


class OverlayList(BaseModel):
    default: DefaultOverlay | None
    overlays: list[OverlayResponse]
    suggested_interface: str
    suggested_port: int
