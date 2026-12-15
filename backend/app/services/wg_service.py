"""
WireGuard Service
=================
All subprocess calls to the wg/wg-quick binaries are centralised here.
Uses 'wg syncconf' to apply config changes without dropping existing connections.
"""

import json
import subprocess
import time
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models.peer import Peer
from app.services.config_service import build_server_allowed_ips, generate_full_server_config
from app.services import connection_log_service, iptables_service
from app.services.route_service import route_lock, reconcile_routes

logger = logging.getLogger(__name__)


ONLINE_THRESHOLD_SECONDS = 180

# Last live-apply failure (None after a successful apply); read by the alert evaluator.
last_apply_error: str | None = None


@dataclass
class PeerStatus:
    public_key: str
    endpoint: str | None
    last_handshake: int  # epoch seconds, 0 = never
    rx_bytes: int
    tx_bytes: int
    is_online: bool


def _run(cmd: list[str], input_data: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        input=input_data,
        capture_output=True,
        text=True,
    )


def set_peer_psk(interface: str, public_key: str, psk: str) -> None:
    """Give one peer of a live interface its preshared key (no full apply: docs/POST-QUANTUM.md)."""
    result = _run(["wg", "set", interface, "peer", public_key, "preshared-key", "/dev/stdin"], input_data=psk + "\n")
    if result.returncode != 0:
        raise RuntimeError(f"wg set {interface} preshared-key: {result.stderr.strip()}")


class ApplyError(RuntimeError):
    """Desired configuration is saved, but live application failed."""


def apply_config(db: Session) -> None:
    global last_apply_error
    with route_lock:
        try:
            _apply_config(db)
            last_apply_error = None
        except Exception as exc:
            logger.exception("Failed to apply saved configuration")
            last_apply_error = str(exc) or exc.__class__.__name__
            raise ApplyError(f"Configuración guardada; aplicación pendiente: {exc}") from exc


def _apply_config(db: Session) -> None:
    """
    Regenerate wg0.conf from DB state and apply via wg syncconf.
    Does not drop existing connections.

    Note: wg syncconf only accepts native wg directives (PrivateKey, ListenPort,
    PublicKey, AllowedIPs, PresharedKey, PersistentKeepalive). wg-quick directives
    like Address, DNS, MTU, PostUp, PostDown must be stripped.

    If the interface doesn't exist yet, uses wg-quick up to create it first.
    """
    from datetime import datetime, timezone
    from app.models.server_config import ServerConfig

    server_cfg = db.query(ServerConfig).first()
    if not server_cfg:
        return

    from app.services.sync_service import refresh_revisions
    refresh_revisions(db)

    # Peers of extra overlays live in their own <iface>.conf (overlay_service).
    peers = db.query(Peer).filter(
        Peer.is_enabled == True,
        Peer.peer_type != "server",
        Peer.overlay_id.is_(None),
    ).all()
    peer_pairs = [(p, build_server_allowed_ips(p)) for p in peers]

    config_str = generate_full_server_config(server_cfg, peer_pairs)
    config_path = Path(settings.wg_config_file)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=config_path.parent, delete=False) as temp:
        temp.write(config_str)
        temp_path = temp.name
    os.replace(temp_path, config_path)

    # Build stripped config for wg syncconf — only native wg directives allowed
    # wg-quick directives: Address, DNS, MTU, PostUp, PostDown
    wg_quick_directives = {"address", "dns", "mtu", "postup", "postdown"}
    stripped_lines = []
    in_interface = True
    for line in config_str.splitlines():
        stripped = line.strip()
        if stripped.lower() == "[peer]":
            in_interface = False
            stripped_lines.append(line)
            continue
        if in_interface:
            key = stripped.split("=")[0].strip().lower() if "=" in stripped else ""
            if key in wg_quick_directives:
                continue
        stripped_lines.append(line)
    stripped_config = "\n".join(stripped_lines)

    # If interface doesn't exist, create it with wg-quick up first
    if not is_interface_up():
        start_time = time.time()
        result = _run(["wg-quick", "up", settings.wg_interface])
        duration_ms = int((time.time() - start_time) * 1000)
        if result.returncode != 0:
            connection_log_service.log_connection(
                db=db,
                event_type="interface_up",
                message=f"Failed to bring up WireGuard interface: {result.stderr.strip()}",
                severity="critical",
                details={"stderr": result.stderr.strip(), "returncode": result.returncode},
                duration_ms=duration_ms,
            )
            raise RuntimeError(f"wg-quick up failed: {result.stderr.strip()}")
        connection_log_service.log_connection(
            db=db,
            event_type="interface_up",
            message="WireGuard interface brought up successfully",
            severity="info",
            duration_ms=duration_ms,
        )

    start_time = time.time()
    result = _run(
        ["wg", "syncconf", settings.wg_interface, "/dev/stdin"],
        input_data=stripped_config,
    )
    duration_ms = int((time.time() - start_time) * 1000)
    if result.returncode != 0:
        connection_log_service.log_connection(
            db=db,
            event_type="config_applied",
            message=f"Failed to apply WireGuard config: {result.stderr.strip()}",
            severity="error",
            details={"stderr": result.stderr.strip(), "returncode": result.returncode},
            duration_ms=duration_ms,
        )
        raise RuntimeError(f"wg syncconf failed: {result.stderr.strip()}")

    # Extra overlays (wg1, wg2, ...): each one is applied on its own and a failure there
    # is logged without blocking wg0, its routes or the firewall.
    from app.services import overlay_service
    overlay_errors = overlay_service.apply_all(db)
    if overlay_errors:
        connection_log_service.log_connection(
            db=db,
            event_type="config_applied",
            message="Some VPN overlays could not be applied",
            severity="error",
            details={"errors": overlay_errors},
        )

    reconcile_routes(db)
    from app.services import exit_service
    exit_service.apply(db)  # syncconf just reset the exit peer's allowed IPs
    iptables_service.apply_iptables_rules(db)
    connection_log_service.log_connection(
        db=db,
        event_type="config_applied",
        message=f"WireGuard config applied successfully ({len(peers)} peers)",
        severity="info",
        details={"peer_count": len(peers)},
        duration_ms=duration_ms,
    )
    

def ensure_interface_up(db: Session) -> None:
    """Ensure WireGuard interface is up. Creates it if needed, applies config."""
    if is_interface_up():
        return
    apply_config(db)


def get_peer_statuses(interface: str = "") -> dict[str, PeerStatus]:
    """
    Run 'wg show <iface> dump' and parse peer status.
    Returns a dict keyed by public_key. Without an interface: the default one plus
    every extra overlay applied by this process.
    """
    if not interface:
        from app.services.overlay_service import known_interfaces

        statuses = _peer_statuses(settings.wg_interface)
        for extra in known_interfaces():
            for key, status in _peer_statuses(extra).items():
                statuses.setdefault(key, status)
        return statuses
    return _peer_statuses(interface)


def _peer_statuses(iface: str) -> dict[str, PeerStatus]:
    result = _run(["wg", "show", iface, "dump"])
    if result.returncode != 0:
        return {}

    statuses: dict[str, PeerStatus] = {}
    lines = result.stdout.strip().splitlines()

    # First line is the interface line — skip it
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 8:
            continue
        public_key = parts[0]
        endpoint = parts[2] if parts[2] != "(none)" else None
        last_handshake = int(parts[4]) if parts[4].isdigit() else 0
        rx_bytes = int(parts[5]) if parts[5].isdigit() else 0
        tx_bytes = int(parts[6]) if parts[6].isdigit() else 0

        now = int(datetime.now(timezone.utc).timestamp())
        is_online = (
            last_handshake > 0
            and (now - last_handshake) < ONLINE_THRESHOLD_SECONDS
        )

        statuses[public_key] = PeerStatus(
            public_key=public_key,
            endpoint=endpoint,
            last_handshake=last_handshake,
            rx_bytes=rx_bytes,
            tx_bytes=tx_bytes,
            is_online=is_online,
        )

    return statuses


def bring_up() -> None:
    start_time = time.time()
    result = _run(["wg-quick", "up", settings.wg_interface])
    duration_ms = int((time.time() - start_time) * 1000)
    if result.returncode != 0:
        raise RuntimeError(f"wg-quick up failed: {result.stderr.strip()}")


def bring_down() -> None:
    start_time = time.time()
    result = _run(["wg-quick", "down", settings.wg_interface])
    duration_ms = int((time.time() - start_time) * 1000)
    if result.returncode != 0:
        raise RuntimeError(f"wg-quick down failed: {result.stderr.strip()}")


def is_interface_up() -> bool:
    result = _run(["wg", "show", settings.wg_interface])
    return result.returncode == 0


def interface_state(iface: str | None = None) -> bool | None:
    """Live state of a WireGuard interface for monitoring: True up, False absent/down,
    None unknown — no `wg` binary on this host, or not allowed to query it (not root)."""
    import shutil

    iface = iface or settings.wg_interface
    if shutil.which("wg") is None:
        return None
    try:
        result = _run(["wg", "show", iface])
    except OSError:
        return None
    if result.returncode == 0:
        return True
    err = (result.stderr or "").lower()
    if "not permitted" in err or "permission denied" in err:
        return None
    return False
