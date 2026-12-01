"""What NetLoom wants a branch router to have, and validation of every value that
ends up inside a router command (nothing user-typed reaches a shell unchecked)."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from app.services.routers.ssh_transport import RouterError

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
KEY_RE = re.compile(r"^[A-Za-z0-9+/]{42,43}=?$")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
DEFAULT_ROUTES = {"0.0.0.0/0", "::/0"}


def check_name(value: str, what: str = "interfaz") -> str:
    if not NAME_RE.fullmatch(value or ""):
        raise RouterError(f"Nombre de {what} inválido: usá letras, números, - o _ (máx. 32)")
    return value


def check_key(value: str | None, what: str) -> str:
    if not value or not KEY_RE.fullmatch(value):
        raise RouterError(f"La clave {what} no tiene formato WireGuard válido")
    return value


def check_host(value: str) -> str:
    if not HOST_RE.fullmatch(value or ""):
        raise RouterError(f"Dirección inválida: {value!r}")
    return value


def normalize_cidrs(values) -> list[str]:
    nets = set()
    for v in values:
        try:
            nets.add(str(ipaddress.ip_network(str(v).strip(), strict=False)))
        except ValueError:
            continue
    return sorted(nets, key=lambda c: (ipaddress.ip_network(c).version, ipaddress.ip_network(c)))


@dataclass
class DesiredTunnel:
    peer_id: int
    peer_name: str
    interface: str
    private_key: str
    public_key: str
    address: str  # tunnel address of the router, e.g. 100.169.0.5/32
    server_public_key: str
    preshared_key: str | None
    endpoint_host: str
    endpoint_port: int
    keepalive: int
    allowed_ips: list[str]
    revision: int
    warnings: list[str] = field(default_factory=list)

    @property
    def marker(self) -> str:
        # Same comment the 1.x manual MikroTik update script uses, so both flows agree.
        return f"netloom-{self.peer_id}"

    @property
    def routes(self) -> list[str]:
        return [c for c in self.allowed_ips if c not in DEFAULT_ROUTES]

    def validate(self) -> "DesiredTunnel":
        check_name(self.interface)
        check_key(self.private_key, "privada del sitio")
        check_key(self.public_key, "pública del sitio")
        check_key(self.server_public_key, "pública del servidor")
        if self.preshared_key:
            check_key(self.preshared_key, "precompartida")
        check_host(self.endpoint_host)
        if not (0 < int(self.endpoint_port) < 65536):
            raise RouterError("Puerto del servidor inválido")
        self.address = str(ipaddress.ip_interface(self.address))
        self.allowed_ips = normalize_cidrs(self.allowed_ips)
        return self


@dataclass
class Inspection:
    """Live state compared with the desired one."""
    deployed: bool
    differences: list[str]
    missing_routes: list[str] = field(default_factory=list)
    extra_routes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def in_sync(self) -> bool:
        return self.deployed and not self.differences

    def as_dict(self) -> dict:
        return {
            "deployed": self.deployed,
            "in_sync": self.in_sync,
            "differences": self.differences,
            "missing_routes": self.missing_routes,
            "extra_routes": self.extra_routes,
            "notes": self.notes,
        }
