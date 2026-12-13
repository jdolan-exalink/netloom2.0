"""Internet gateway ("exit node"): full-tunnel traffic leaves through a chosen peer.

The hub keeps 0.0.0.0/0 out of wg0.conf (wg-quick would otherwise steal the host's own
default route on restart). After every `wg syncconf` it adds 0.0.0.0/0 to the exit peer's
allowed IPs at runtime and steers packets that come *in* on wg0 with policy routing:

  30980  iif wg0 from <exit ip>         → main   (the exit's own traffic never loops back)
  30990  iif wg0 lookup main suppress_prefixlength 0   (VPN and LAN routes still win)
  31000  iif wg0                        → table 51900: default dev wg0 → the exit peer

The exit peer forwards and masquerades (the mesh agent does it when /config says exit_node).
IPv4 only for now.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import subprocess

from sqlalchemy.orm import Session

from app.config import settings
from app.models.peer import Peer
from app.models.server_config import ServerConfig

logger = logging.getLogger(__name__)

TABLE = "51900"
PRIORITIES = ("30980", "30990", "31000")


def exit_peer(db: Session, cfg: ServerConfig | None = None) -> Peer | None:
    cfg = cfg or db.query(ServerConfig).first()
    if not cfg or not cfg.exit_peer_id:
        return None
    peer = db.get(Peer, cfg.exit_peer_id)
    if not peer or not peer.is_enabled or peer.revoked_at is not None or peer.peer_type == "server":
        return None
    if getattr(peer, "overlay_id", None) is not None:
        return None  # the exit gateway only serves the default overlay (wg0)
    return peer


def plan(peer: Peer | None, iface: str) -> list[list[str]]:
    """Commands that bring the kernel to the wanted state. Cleanup always runs first."""
    cmds = [["ip", "rule", "del", "priority", p] for p in PRIORITIES]
    cmds.append(["ip", "route", "flush", "table", TABLE])
    if peer is None:
        return cmds
    from app.services.config_service import build_server_allowed_ips

    ip = str(ipaddress.ip_interface(peer.assigned_ip).ip)
    allowed = [*build_server_allowed_ips(peer), "0.0.0.0/0"]
    cmds += [
        ["wg", "set", iface, "peer", peer.public_key, "allowed-ips", ",".join(allowed)],
        ["ip", "route", "replace", "default", "dev", iface, "table", TABLE],
        ["ip", "rule", "add", "priority", PRIORITIES[0], "iif", iface, "from", ip, "lookup", "main"],
        ["ip", "rule", "add", "priority", PRIORITIES[1], "iif", iface, "lookup", "main", "suppress_prefixlength", "0"],
        ["ip", "rule", "add", "priority", PRIORITIES[2], "iif", iface, "lookup", TABLE],
    ]
    return cmds


def apply(db: Session) -> None:
    for cmd in plan(exit_peer(db), settings.wg_interface):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as e:
            logger.warning("exit gateway: %s: %s", " ".join(cmd), e)
            return
        # Deletes of rules that aren't there fail on purpose; anything else is worth a log line.
        if r.returncode and cmd[2] not in ("del", "flush"):
            logger.warning("exit gateway: %s: %s", " ".join(cmd), r.stderr.strip())


def remote_subnets(peer: Peer) -> list[str]:
    return json.loads(peer.remote_subnets) if peer.remote_subnets else []
