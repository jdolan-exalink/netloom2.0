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
        has_start = self.port_start is not None
        has_end = self.port_end is not None
        if has_start != has_end:
            raise ValueError("Completá el puerto inicial y el final")
        if not has_start:
            # A full destination has no protocol.
            self.protocol = None
            return self
        if not (1 <= self.port_start <= 65535) or not (1 <= self.port_end <= 65535):
            raise ValueError("Los puertos deben estar entre 1 y 65535")
        if self.port_start > self.port_end:
            raise ValueError("El puerto inicial no puede ser mayor que el final")
        if self.protocol is None:
            self.protocol = "tcp"
        return self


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


class IpGroupCreate(BaseModel):
    name: str
    network_id: int
    description: str | None = None
    entries: list[IpGroupEntryCreate] = []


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
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
