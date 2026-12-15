import ipaddress

from pydantic import BaseModel, field_validator

from app.services.dns_service import valid_name


class GatewayNetwork(BaseModel):
    id: int
    name: str
    subnet: str


class SiteGateway(BaseModel):
    """A peer that routes LANs into the VPN (egress gateway)."""
    peer_id: int
    name: str
    address: str
    online: bool
    subnets: list[str]
    networks: list[GatewayNetwork]


class ExitCandidate(BaseModel):
    peer_id: int
    name: str
    peer_type: str
    online: bool


class GatewaysResponse(BaseModel):
    sites: list[SiteGateway]
    exit_peer_id: int | None
    exit_candidates: list[ExitCandidate]


class ExitUpdate(BaseModel):
    peer_id: int | None


class DnsSettings(BaseModel):
    enabled: bool
    domain: str
    upstream: str | None = None
    hub_ip: str


class DnsSettingsUpdate(BaseModel):
    enabled: bool | None = None
    domain: str | None = None
    upstream: str | None = None

    @field_validator("domain")
    @classmethod
    def domain_ok(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip().strip(".").lower()
        if not valid_name(v):
            raise ValueError("Dominio inválido: letras, números y guiones, separados por puntos")
        return v

    @field_validator("upstream")
    @classmethod
    def upstream_ok(cls, v: str | None) -> str | None:
        if v is None:
            return v
        parts = [p.strip() for p in v.split(",") if p.strip()]
        for p in parts:
            try:
                ipaddress.ip_address(p)
            except ValueError:
                raise ValueError(f"«{p}» no es una dirección IP") from None
        return ", ".join(parts) or None


class DnsRecordOut(BaseModel):
    id: int | None  # None: generated from a device
    name: str
    fqdn: str
    address: str
    source: str  # "device" | "custom" | "hub"


class DnsRecordCreate(BaseModel):
    name: str
    address: str

    @field_validator("name")
    @classmethod
    def name_ok(cls, v: str) -> str:
        v = v.strip().strip(".").lower()
        if not valid_name(v):
            raise ValueError("Nombre inválido: letras, números y guiones, separados por puntos")
        return v

    @field_validator("address")
    @classmethod
    def address_ok(cls, v: str) -> str:
        try:
            return str(ipaddress.ip_address(v.strip()))
        except ValueError:
            raise ValueError("Tiene que ser una dirección IPv4 o IPv6") from None


def _forward_domain(v: str) -> str:
    v = (v or "").strip().strip(".").lower()
    if not valid_name(v):
        raise ValueError("Dominio inválido: letras, números y guiones, separados por puntos")
    return v


def _forward_servers(v: list[str]) -> list[str]:
    out = []
    for s in v:
        try:
            out.append(str(ipaddress.ip_address(s.strip())))
        except ValueError:
            raise ValueError(f"«{s}» no es una dirección IP") from None
    if not 1 <= len(out) <= 3:
        raise ValueError("Entre 1 y 3 servidores DNS")
    return out


class DnsForwardOut(BaseModel):
    id: int
    domain: str
    servers: list[str]
    group_ids: list[int]
    enabled: bool


class DnsForwardCreate(BaseModel):
    domain: str
    servers: list[str]
    group_ids: list[int] = []
    enabled: bool = True

    @field_validator("domain")
    @classmethod
    def domain_ok(cls, v: str) -> str:
        return _forward_domain(v)

    @field_validator("servers")
    @classmethod
    def servers_ok(cls, v: list[str]) -> list[str]:
        return _forward_servers(v)


class DnsForwardUpdate(BaseModel):
    servers: list[str] | None = None
    group_ids: list[int] | None = None
    enabled: bool | None = None

    @field_validator("servers")
    @classmethod
    def servers_ok(cls, v):
        return v if v is None else _forward_servers(v)
