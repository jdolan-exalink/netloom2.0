import ipaddress
import re
from datetime import datetime
from ipaddress import IPv4Address, IPv4Network
from typing import Literal

from pydantic import BaseModel, field_validator, model_validator

Protocol = Literal["tcp", "udp", "both"]


def _normalize_destination(value: str) -> str:
    """Accept a host IP or a CIDR and return the canonical form.

    Hosts are stored without the /32 suffix to keep existing data and the UI
    readable; subnets keep their prefix.
    """
    value = value.strip()
    if "/" not in value:
        return str(IPv4Address(value))
    return str(IPv4Network(value, strict=False))


_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_domain(value: str) -> str:
    """A domain destination in its stored form: lowercase ASCII (IDNA), no trailing dot.

    Exact names (`intranet.empresa.com`) or a leading wildcard (`*.empresa.local`, with at least
    two labels after it). Never a URL, a path, a port or an IP address. Raises ValueError.
    """
    name = str(value).strip().rstrip(".").lower()
    if not name:
        raise ValueError("Escribí un dominio")
    if any(c in name for c in "/:@ \t?#"):
        raise ValueError("Solo el nombre, sin https://, ruta ni puerto")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        raise ValueError("Es una IP: cargala como IP")
    wildcard = name.startswith("*.")
    base = name[2:] if wildcard else name
    if "*" in base:
        raise ValueError("El comodín solo puede ir al principio: *.empresa.local")
    try:
        labels = [part.encode("idna").decode("ascii") if part else "" for part in base.split(".")]
    except UnicodeError as exc:
        raise ValueError("Nombre de dominio inválido") from exc
    if any(not _LABEL.match(label) for label in labels):
        raise ValueError("Nombre de dominio inválido")
    if len(labels) < 2:
        raise ValueError("Usá el nombre completo, por ejemplo intranet.empresa.com")
    if labels[-1].isdigit():
        raise ValueError("Nombre de dominio inválido")  # no top-level domain is all digits (10.10.300.1)
    ascii_name = ".".join(labels)
    if len(ascii_name) + (2 if wildcard else 0) > 253:
        raise ValueError("El dominio es demasiado largo")
    return f"*.{ascii_name}" if wildcard else ascii_name


def _check_ports(model):
    """Both ends or none; no port means the whole destination (and then no protocol)."""
    has_start = model.port_start is not None
    has_end = model.port_end is not None
    if has_start != has_end:
        raise ValueError("Completá el puerto inicial y el final")
    if not has_start:
        model.protocol = None
        return model
    if not (1 <= model.port_start <= 65535) or not (1 <= model.port_end <= 65535):
        raise ValueError("Los puertos deben estar entre 1 y 65535")
    if model.port_start > model.port_end:
        raise ValueError("El puerto inicial no puede ser mayor que el final")
    if model.protocol is None:
        model.protocol = "tcp"
    return model


class IpGroupEntryCreate(BaseModel):
    """One destination of a resource: full IP/CIDR, optionally a port range."""

    ip_address: str
    protocol: Protocol | None = None
    port_start: int | None = None
    port_end: int | None = None
    label: str | None = None

    @field_validator("ip_address", mode="before")
    @classmethod
    def _destination(cls, v: object) -> str:
        try:
            return _normalize_destination(str(v))
        except ValueError as exc:
            raise ValueError("IP o CIDR inválido") from exc

    @field_validator("protocol", mode="before")
    @classmethod
    def _blank_protocol(cls, v: object) -> object:
        return None if v in (None, "", "any") else v

    @model_validator(mode="after")
    def _ports(self) -> "IpGroupEntryCreate":
        return _check_ports(self)


class IpGroupEntryUpdate(BaseModel):
    ip_address: str | None = None
    protocol: Protocol | None = None
    port_start: int | None = None
    port_end: int | None = None
    label: str | None = None


class IpGroupEntryResponse(BaseModel):
    id: int
    ip_group_id: int
    ip_address: str
    protocol: str | None = None
    port_start: int | None = None
    port_end: int | None = None
    port_label: str | None = None
    label: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class IpGroupDomainCreate(BaseModel):
    """A destination given by name: exact (resolved by the hub) or `*.` wildcard (DNS only)."""

    name: str
    protocol: Protocol | None = None
    port_start: int | None = None
    port_end: int | None = None
    label: str | None = None
    # Accept private answers (RFC1918, 100.64/10, ULA) from the public DNS. Off: only the
    # organization's own DNS (a split DNS rule) may point a domain at private addresses.
    trust_public_private: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v: object) -> str:
        return normalize_domain(str(v))

    @field_validator("protocol", mode="before")
    @classmethod
    def _blank_protocol(cls, v: object) -> object:
        return None if v in (None, "", "any") else v

    @model_validator(mode="after")
    def _ports(self) -> "IpGroupDomainCreate":
        return _check_ports(self)


class IpGroupDomainUpdate(BaseModel):
    trust_public_private: bool | None = None
    label: str | None = None


class DroppedAddress(BaseModel):
    ip: str
    # loopback, unspecified, multicast, link_local, broadcast, reserved, hub, endpoint, vpn,
    # private_public_dns (a private answer from the public DNS), stale (24 h without an answer)
    reason: str


class IpGroupDomainResponse(BaseModel):
    id: int
    ip_group_id: int
    name: str
    wildcard: bool
    protocol: str | None = None
    port_start: int | None = None
    port_end: int | None = None
    port_label: str | None = None
    label: str | None = None
    # Last good answer, IPv4 first. IPv6 is shown but not applied (the hub firewall is IPv4 only).
    resolved_ips: list[str] = []
    resolved_at: datetime | None = None
    last_attempt_at: datetime | None = None
    next_resolve_at: datetime | None = None
    last_error: str | None = None
    trust_public_private: bool = False
    dropped: list[DroppedAddress] = []
    created_at: datetime


class IpGroupCreate(BaseModel):
    name: str
    network_id: int
    description: str | None = None
    entries: list[IpGroupEntryCreate] = []
    domains: list[IpGroupDomainCreate] = []


class IpGroupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class IpGroupResponse(BaseModel):
    id: int
    org_id: int = 1
    name: str
    network_id: int
    network_name: str | None = None
    subnet: str | None = None
    description: str | None = None
    entry_count: int = 0
    entries: list[IpGroupEntryResponse] = []
    domain_count: int = 0
    domains: list[IpGroupDomainResponse] = []
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
