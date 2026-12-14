"""Multi-network: extra WireGuard overlays, one interface each (wg1, wg2, ...).

The interface described by server_config (settings.wg_interface, wg0) is the implicit
*default overlay*. Peers with overlay_id NULL belong to it and nothing here touches them:
their client configs, digests and the wg0.conf stay exactly as before.

Every overlay gets its own key pair, UDP port, subnet and /etc/wireguard/<iface>.conf.
Traffic between overlays is always dropped at the hub; an isolated overlay (the default)
cannot talk to the default overlay either. See docs/MULTI-NETWORK.md.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models.network import Network
from app.models.overlay import Overlay
from app.models.peer import Peer
from app.models.server_config import ServerConfig

logger = logging.getLogger(__name__)

IFACE_RE = re.compile(r"^wg[0-9]{1,3}$")
FIRST_PORT = 51821
MIN_PREFIX, MAX_PREFIX = 16, 29


class OverlayError(ValueError):
    """Invalid overlay data (the API answers 422)."""


class OverlayConflict(ValueError):
    """The overlay clashes with something that exists (the API answers 409)."""


# ── lookups ───────────────────────────────────────────────────────────────────

def list_overlays(db: Session, scope=None) -> list[Overlay]:
    from app.services.tenancy import scoped

    return scoped(db.query(Overlay), Overlay, scope).order_by(Overlay.id).all()


def get_overlay(db: Session, overlay_id: int) -> Overlay | None:
    return db.get(Overlay, overlay_id)


def default_subnet(db: Session) -> str:
    cfg = db.query(ServerConfig).first()
    if cfg and cfg.address:
        return str(ipaddress.ip_network(cfg.address, strict=False))
    return str(ipaddress.ip_network(settings.subnet, strict=False))


def default_interface(db: Session | None = None) -> str:
    return settings.wg_interface


def interface_map(db: Session) -> dict[int, str]:
    """overlay id → interface name, for every overlay (enabled or not)."""
    return {o.id: o.interface_name for o in db.query(Overlay).all()}


def interface_for(db: Session, peer: Peer, ifaces: dict[int, str] | None = None) -> str:
    if peer.overlay_id is None:
        return settings.wg_interface
    ifaces = ifaces if ifaces is not None else interface_map(db)
    return ifaces.get(peer.overlay_id, settings.wg_interface)


def peer_count(db: Session, overlay_id: int) -> int:
    return db.query(Peer).filter(Peer.overlay_id == overlay_id).count()


def counts_by_overlay(db: Session, scope=None) -> dict[int | None, int]:
    from sqlalchemy import func

    from app.services.tenancy import scoped

    rows = (
        scoped(db.query(Peer.overlay_id, func.count(Peer.id)), Peer, scope)
        .filter(Peer.peer_type != "server")
        .group_by(Peer.overlay_id)
        .all()
    )
    return {overlay_id: count for overlay_id, count in rows}


# ── reachability between overlays ─────────────────────────────────────────────

def can_reach(a: int | None, b: int | None, overlays: dict[int, Overlay]) -> bool:
    """May a peer in overlay `a` reach something behind overlay `b`? (None = default overlay)."""
    if a == b:
        return True
    if a is not None and b is not None:
        return False  # two extra overlays never talk to each other
    extra = overlays.get(a if a is not None else b)
    return bool(extra is not None and not extra.isolated)


# ── the hub side of a peer's tunnel ───────────────────────────────────────────

class OverlayServerView:
    """server_config as seen by a peer of an extra overlay.

    Everything not overridden comes from server_config (firewall switch, mesh, domain...).
    The hub DNS also listens on the overlay's hub address (app.dns): with internal DNS on,
    peers get that address unless the overlay sets its own DNS. The exit gateway only exists
    on the default overlay.
    """

    def __init__(self, cfg: ServerConfig, overlay: Overlay):
        self._cfg = cfg
        self.overlay = overlay
        self.interface_name = overlay.interface_name
        self.private_key = overlay.private_key
        self.public_key = overlay.public_key
        self.listen_port = overlay.listen_port
        self.address = overlay.address
        self.mtu = overlay.mtu
        self.endpoint = overlay.endpoint or cfg.endpoint
        self.dns = overlay.dns or cfg.dns
        # An explicit overlay DNS is the admin's choice for that network and wins.
        self.dns_enabled = bool(cfg.dns_enabled) and not overlay.dns
        self.exit_peer_id = None

    def __getattr__(self, name):
        return getattr(self._cfg, name)


def server_view(db: Session, peer: Peer, cfg: ServerConfig | None = None):
    """The ServerConfig-like object to build this peer's client config with.

    Default-overlay peers get server_config itself, so their configs are byte-identical.
    """
    cfg = cfg if cfg is not None else db.query(ServerConfig).first()
    if cfg is None or peer.overlay_id is None:
        return cfg
    overlay = db.get(Overlay, peer.overlay_id)
    if overlay is None:
        return cfg
    return OverlayServerView(cfg, overlay)


def peer_subnet(db: Session, peer: Peer) -> str:
    if peer.overlay_id is not None:
        overlay = db.get(Overlay, peer.overlay_id)
        if overlay is not None:
            return str(ipaddress.ip_network(overlay.subnet, strict=False))
    return default_subnet(db)


def allocate_ip(db: Session, overlay: Overlay | None, exclude_peer_id: int | None = None) -> str:
    """Next free /32 in the overlay's subnet (default overlay: settings.subnet, as always)."""
    from app.utils.ip_utils import get_next_available_ip

    query = db.query(Peer.assigned_ip)
    if exclude_peer_id:
        query = query.filter(Peer.id != exclude_peer_id)
    used = [row[0] for row in query.all()]
    subnet = overlay.subnet if overlay is not None else settings.subnet
    return get_next_available_ip(subnet, used)


# ── validation ────────────────────────────────────────────────────────────────

def _reserved_ports(db: Session) -> set[int]:
    cfg = db.query(ServerConfig).first()
    ports = {settings.server_port, 51820}
    if cfg:
        ports.add(cfg.listen_port)
    if settings.stun_enabled:
        ports.update({settings.stun_port, settings.stun_port + 1})
    return ports


def suggest_port(db: Session) -> int:
    used = _reserved_ports(db) | {row[0] for row in db.query(Overlay.listen_port).all()}
    port = FIRST_PORT
    while port in used:
        port += 1
    return port


def suggest_interface(db: Session) -> str:
    used = {row[0] for row in db.query(Overlay.interface_name).all()} | {settings.wg_interface, "wg0"}
    for n in range(1, 1000):
        name = f"wg{n}"
        if name not in used:
            return name
    raise OverlayConflict("No quedan nombres de interfaz libres")


def _parse_subnet(subnet: str) -> ipaddress.IPv4Network:
    try:
        net = ipaddress.ip_network(subnet.strip(), strict=False)
    except ValueError as exc:
        raise OverlayError(f"Subred inválida: {subnet}") from exc
    if net.version != 4:
        raise OverlayError("Sólo se admiten subredes IPv4")
    if not MIN_PREFIX <= net.prefixlen <= MAX_PREFIX:
        raise OverlayError(f"La subred debe estar entre /{MIN_PREFIX} y /{MAX_PREFIX}")
    return net


def validate_interface(db: Session, name: str, overlay_id: int | None = None) -> str:
    name = (name or "").strip()
    if not IFACE_RE.match(name):
        raise OverlayError("El nombre de interfaz debe ser wgN (por ejemplo wg1)")
    if name in {settings.wg_interface, "wg0"}:
        raise OverlayError(f"{name} es la red VPN principal")
    clash = db.query(Overlay).filter(Overlay.interface_name == name, Overlay.id != (overlay_id or 0)).first()
    if clash:
        raise OverlayConflict(f"La interfaz {name} ya la usa {clash.name}")
    return name


def validate_port(db: Session, port: int, overlay_id: int | None = None) -> int:
    if not 1 <= int(port) <= 65535:
        raise OverlayError("Puerto UDP inválido")
    if port in _reserved_ports(db):
        raise OverlayConflict(f"El puerto {port} ya lo usa el servidor")
    clash = db.query(Overlay).filter(Overlay.listen_port == port, Overlay.id != (overlay_id or 0)).first()
    if clash:
        raise OverlayConflict(f"El puerto {port} ya lo usa {clash.name}")
    return int(port)


def validate_subnet(db: Session, subnet: str, overlay_id: int | None = None) -> str:
    net = _parse_subnet(subnet)
    if net.overlaps(ipaddress.ip_network(default_subnet(db), strict=False)) or net.overlaps(
        ipaddress.ip_network(settings.subnet, strict=False)
    ):
        raise OverlayConflict("La subred se solapa con la red VPN principal")
    for other in db.query(Overlay).filter(Overlay.id != (overlay_id or 0)).all():
        if net.overlaps(ipaddress.ip_network(other.subnet, strict=False)):
            raise OverlayConflict(f"La subred se solapa con la red {other.name}")
    for network in db.query(Network).all():
        try:
            lan = ipaddress.ip_network(network.subnet, strict=False)
        except ValueError:
            continue
        if net.overlaps(lan):
            raise OverlayConflict(f"La subred se solapa con la LAN {network.name}")
    return str(net)


def overlapping_overlay(db: Session, subnet: str) -> Overlay | None:
    """An overlay whose tunnel subnet overlaps `subnet` (LANs must never use those ranges)."""
    try:
        target = ipaddress.ip_network(subnet, strict=False)
    except ValueError:
        return None
    for overlay in db.query(Overlay).all():
        if target.overlaps(ipaddress.ip_network(overlay.subnet, strict=False)):
            return overlay
    return None


def _validate_name(db: Session, name: str, overlay_id: int | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise OverlayError("El nombre es obligatorio")
    clash = db.query(Overlay).filter(Overlay.name == name, Overlay.id != (overlay_id or 0)).first()
    if clash:
        raise OverlayConflict(f"Ya existe una red llamada {name}")
    return name


# ── CRUD ──────────────────────────────────────────────────────────────────────

def create_overlay(db: Session, data, org_id: int | None = None) -> Overlay:
    from app.utils.ip_utils import get_server_ip
    from app.utils.wg_keygen import safe_generate_keypair

    name = _validate_name(db, data.name)
    subnet = validate_subnet(db, data.subnet)
    iface = validate_interface(db, data.interface_name) if data.interface_name else suggest_interface(db)
    port = validate_port(db, data.listen_port) if data.listen_port else suggest_port(db)
    private_key, public_key = safe_generate_keypair()
    overlay = Overlay(
        name=name,
        interface_name=iface,
        subnet=subnet,
        address=get_server_ip(subnet),
        listen_port=port,
        private_key=private_key,
        public_key=public_key,
        mtu=data.mtu if data.mtu is not None else 1420,
        dns=(data.dns or None),
        endpoint=(data.endpoint or None),
        enabled=data.enabled,
        isolated=data.isolated,
        description=data.description,
        org_id=org_id or 1,
    )
    db.add(overlay)
    db.commit()
    db.refresh(overlay)
    return overlay


def update_overlay(db: Session, overlay: Overlay, data) -> Overlay:
    """Name, description, port, MTU, DNS, endpoint, isolation and enabled may change.

    The subnet and interface are fixed once peers may hold addresses in it: changing them
    would re-address every device of the network (delete and recreate the overlay instead).
    """
    fields = data.model_fields_set
    if "name" in fields and data.name is not None:
        overlay.name = _validate_name(db, data.name, overlay.id)
    if "listen_port" in fields and data.listen_port is not None:
        overlay.listen_port = validate_port(db, data.listen_port, overlay.id)
    if "mtu" in fields:
        overlay.mtu = data.mtu
    if "dns" in fields:
        overlay.dns = data.dns or None
    if "endpoint" in fields:
        overlay.endpoint = data.endpoint or None
    if "description" in fields:
        overlay.description = data.description
    if "isolated" in fields and data.isolated is not None:
        overlay.isolated = data.isolated
    if "enabled" in fields and data.enabled is not None:
        overlay.enabled = data.enabled
    db.commit()
    db.refresh(overlay)
    return overlay


def delete_overlay(db: Session, overlay: Overlay) -> str:
    if peer_count(db, overlay.id):
        raise OverlayConflict("La red tiene equipos: movelos o eliminalos antes de borrarla")
    iface = overlay.interface_name
    db.delete(overlay)
    db.commit()
    return iface


# ── the hub: /etc/wireguard/<iface>.conf and the interface ────────────────────

def _run(cmd: list[str], input_data: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=input_data, capture_output=True, text=True, timeout=30)


def config_path(iface: str) -> Path:
    return Path(settings.wg_config_path) / f"{iface}.conf"


def server_config_text(db: Session, overlay: Overlay) -> str:
    from app.services.config_service import build_server_allowed_ips, generate_full_server_config

    peers = (
        db.query(Peer)
        .filter(Peer.overlay_id == overlay.id, Peer.is_enabled == True, Peer.peer_type != "server")  # noqa: E712
        .order_by(Peer.id)
        .all()
    )
    return generate_full_server_config(overlay, [(p, build_server_allowed_ips(p)) for p in peers], hooks=False)


def _strip_wg_quick(config_str: str) -> str:
    """wg syncconf only takes native wg directives."""
    wg_quick = {"address", "dns", "mtu", "postup", "postdown"}
    out, in_interface = [], True
    for line in config_str.splitlines():
        stripped = line.strip()
        if stripped.lower() == "[peer]":
            in_interface = False
        elif in_interface and "=" in stripped and stripped.split("=")[0].strip().lower() in wg_quick:
            continue
        out.append(line)
    return "\n".join(out)


def interface_up(iface: str) -> bool:
    try:
        return _run(["wg", "show", iface]).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _write_config(iface: str, text: str) -> None:
    path = config_path(iface)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        temp.write(text)
        temp_path = temp.name
    os.chmod(temp_path, 0o600)
    os.replace(temp_path, path)


def apply_overlay(db: Session, overlay: Overlay) -> None:
    """Write the overlay's .conf and bring the interface to the wanted state."""
    iface = overlay.interface_name
    if not IFACE_RE.match(iface) or iface == settings.wg_interface:
        raise RuntimeError(f"Interfaz inválida: {iface}")
    text = server_config_text(db, overlay)
    _write_config(iface, text)
    up = interface_up(iface)
    if not overlay.enabled:
        if up:
            result = _run(["wg-quick", "down", iface])
            if result.returncode != 0:
                raise RuntimeError(f"wg-quick down {iface}: {result.stderr.strip()}")
        return
    if not up:
        result = _run(["wg-quick", "up", iface])
        if result.returncode != 0:
            raise RuntimeError(f"wg-quick up {iface}: {result.stderr.strip()}")
    result = _run(["wg", "syncconf", iface, "/dev/stdin"], input_data=_strip_wg_quick(text))
    if result.returncode != 0:
        raise RuntimeError(f"wg syncconf {iface}: {result.stderr.strip()}")


def apply_all(db: Session) -> list[str]:
    """Apply every overlay; one failing overlay never blocks the others (nor wg0).

    Returns the error messages (empty when everything applied).
    """
    errors: list[str] = []
    overlays = list_overlays(db)
    _remember_interfaces(overlays)
    for overlay in overlays:
        try:
            apply_overlay(db, overlay)
        except Exception as exc:  # noqa: BLE001 — logged and reported, wg0 keeps going
            logger.warning("overlay %s (%s): %s", overlay.name, overlay.interface_name, exc)
            errors.append(f"{overlay.interface_name}: {exc}")
    return errors


def remove_interface(iface: str) -> None:
    """Take a deleted overlay's interface down and drop its .conf (best effort)."""
    if not IFACE_RE.match(iface) or iface == settings.wg_interface:
        return
    try:
        if interface_up(iface):
            _run(["wg-quick", "down", iface])
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("overlay %s: wg-quick down: %s", iface, exc)
    try:
        config_path(iface).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("overlay %s: could not remove config: %s", iface, exc)
    _known_interfaces.discard(iface)


# Interfaces of the extra overlays, remembered at apply time so live status
# (wg show) can include their peers without a database session.
_known_interfaces: set[str] = set()


def _remember_interfaces(overlays: list[Overlay]) -> None:
    _known_interfaces.clear()
    _known_interfaces.update(o.interface_name for o in overlays if o.enabled and IFACE_RE.match(o.interface_name))


def known_interfaces() -> list[str]:
    return sorted(_known_interfaces)
