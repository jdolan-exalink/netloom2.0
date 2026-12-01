"""Resolve the VPN subnet.

NETLOOM_SUBNET may be a fixed CIDR or ``auto`` (the default). With ``auto`` a
fresh install picks a random /16 inside 100.64.0.0/10, the way NetBird and
Netmaker do, so two NetLoom installs (or NetLoom next to NetBird/Tailscale)
rarely collide. Once the server exists, the subnet is whatever its address says.
"""
import ipaddress
import subprocess

from app.config import settings
from app.utils.ip_utils import random_vpn_subnet

AUTO_VALUES = {"", "auto", "random"}


def is_auto() -> bool:
    return (settings.subnet or "").strip().lower() in AUTO_VALUES


def _local_ipv4_networks() -> list[str]:
    """IPv4 networks already present on this host, to avoid picking an overlapping one."""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    nets = []
    for line in out.splitlines():
        parts = line.split()
        if "inet" in parts:
            try:
                nets.append(str(ipaddress.ip_interface(parts[parts.index("inet") + 1]).network))
            except (ValueError, IndexError):
                continue
    return nets


def pick_new_subnet() -> str:
    """Subnet for a fresh install: the fixed one, or a random /16."""
    if not is_auto():
        return settings.subnet
    return random_vpn_subnet(avoid=_local_ipv4_networks())


def current_subnet(db=None) -> str:
    """The VPN subnet in use. With ``auto`` it comes from the server address."""
    if not is_auto():
        return settings.subnet
    from app.database import SessionLocal
    from app.models.server_config import ServerConfig

    own = db is None
    session = db or SessionLocal()
    try:
        cfg = session.query(ServerConfig).first()
    finally:
        if own:
            session.close()
    if cfg and cfg.address:
        return str(ipaddress.ip_network(cfg.address, strict=False))
    raise RuntimeError("VPN subnet is 'auto' but the server is not initialised yet")
