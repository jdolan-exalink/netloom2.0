"""Who has the current configuration: clients (app or manual) and routers (SSH)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.config_revision import ConfigRevision
from app.models.peer import Peer
from app.models.router_target import RouterTarget


def _iso(dt: datetime | None) -> str | None:
    if not dt:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def _applied_routes(db: Session, peer_id: int, revision: int | None) -> set[str]:
    """Routes recorded in the revision the device actually applied."""
    if revision is None:
        return set()
    row = (
        db.query(ConfigRevision)
        .filter(ConfigRevision.peer_id == peer_id, ConfigRevision.revision_number == revision)
        .order_by(ConfigRevision.id.desc())
        .first()
    )
    if not row or not row.changes:
        return set()
    try:
        return set(json.loads(row.changes).get("allowed_ips") or [])
    except (TypeError, ValueError):
        return set()


def route_diff(db: Session, peer: Peer, applied_revision: int | None, current_revision: int) -> tuple[list[str], list[str]]:
    """Routes the device should have minus the ones in the revision it applied.

    Same revision means same routes, so the compiler only runs when there is drift.
    """
    if applied_revision is not None and applied_revision == current_revision:
        return [], []
    from app.services.policy_compiler import compile_client_allowed_ips

    desired = set(compile_client_allowed_ips(db, peer.id))
    applied = _applied_routes(db, peer.id, applied_revision)
    return sorted(desired - applied), sorted(applied - desired)


def router_dict(t: RouterTarget) -> dict:
    peer = t.peer
    return {
        "id": t.id,
        "peer_id": t.peer_id,
        "peer_name": peer.name if peer else None,
        "vendor": t.vendor,
        "host": t.host,
        "port": t.port,
        "username": t.username,
        "auth_method": t.auth_method,
        "has_secret": bool(t.secret_encrypted),
        "interface_name": t.interface_name,
        "host_key_fingerprint": t.host_key_fingerprint,
        "auto_sync": t.auto_sync,
        "applied_revision": t.applied_revision,
        "config_revision": peer.config_revision if peer else None,
        "outdated": bool(peer and t.applied_revision != peer.config_revision),
        "last_status": t.last_status,
        "last_message": t.last_message,
        "last_checked_at": _iso(t.last_checked_at),
        "last_synced_at": _iso(t.last_synced_at),
    }


def channel_for(peer: Peer, target: RouterTarget | None) -> str:
    if target:
        return "router_ssh"
    if peer.peer_type == "roadwarrior" and (peer.os or peer.last_seen_at):
        return "app"  # the NetLoom client polls /config/version and applies on its own
    return "manual"


def state_for(peer: Peer, channel: str, target: RouterTarget | None) -> tuple[str, str]:
    if not peer.is_enabled:
        return "disabled", "Deshabilitado"
    current = peer.applied_config_revision is not None and peer.applied_config_revision == peer.config_revision
    if channel == "router_ssh":
        if target.last_status in ("unreachable", "auth_failed", "host_key_mismatch", "error", "conflict"):
            return "error", target.last_message or "Error en la última operación"
        if target.applied_revision == peer.config_revision and target.last_status == "in_sync":
            return "in_sync", "El router tiene la configuración actual"
        if target.applied_revision is None and target.last_status in ("never", "connected", "not_deployed"):
            return "never", "Túnel sin desplegar: usá «Desplegar»"
        if target.last_status == "drift":
            return "outdated", target.last_message or "El router tiene diferencias"
        auto = " (se sincroniza solo)" if target.auto_sync else ""
        return "outdated", f"Hay cambios para enviar al router{auto}"
    if current:
        return "in_sync", "Confirmó la configuración actual"
    if channel == "app":
        return "outdated", "La app NetLoom aplica la revisión nueva en su próxima consulta"
    if not peer.last_config_downloaded_at:
        return "never", "Nunca se descargó la configuración"
    if peer.peer_type == "branch_office":
        return "outdated", "Configuración manual: aplicá el script de actualización o configurá SSH"
    return "outdated", "Configuración manual: volvé a descargar el archivo o el QR"


def build(db: Session, scope=None) -> dict:
    from app.services.sync_service import refresh_revisions
    from app.services.wg_service import get_peer_statuses

    refresh_revisions(db)
    try:
        wg = get_peer_statuses()
    except OSError:
        wg = {}
    from app.services.tenancy import scoped

    targets = {t.peer_id: t for t in scoped(db.query(RouterTarget), RouterTarget, scope).all()}
    items = []
    for peer in scoped(db.query(Peer), Peer, scope).filter(Peer.is_system.is_(False)).order_by(Peer.name).all():
        if peer.peer_type == "server":
            continue
        target = targets.get(peer.id)
        channel = channel_for(peer, target)
        state, message = state_for(peer, channel, target)
        status = wg.get(peer.public_key)
        applied_rev = target.applied_revision if target else peer.applied_config_revision
        missing_routes, extra_routes = route_diff(db, peer, applied_rev, peer.config_revision)
        items.append({
            "peer_id": peer.id,
            "name": peer.name,
            "peer_type": peer.peer_type,
            "device_type": peer.device_type,
            "user": peer.user.username if peer.user else None,
            "channel": channel,
            "state": state,
            "message": message,
            "config_revision": peer.config_revision,
            "applied_revision": peer.applied_config_revision,
            "last_applied_at": _iso(peer.last_config_applied_at),
            "last_seen_at": _iso(peer.last_seen_at),
            "online": bool(status and status.is_online),
            "router": router_dict(target) if target else None,
            "missing_routes": missing_routes,
            "extra_routes": extra_routes,
        })
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {"items": items, "counts": counts}
