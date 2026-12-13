"""Orchestration: desired state from the policy compiler, SSH session, bookkeeping."""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.peer import Peer
from app.models.router_target import RouterTarget
from app.models.server_config import ServerConfig
from app.services.routers.desired import DesiredTunnel, Inspection
from app.services.routers.mikrotik import MikroTikDriver, redact
from app.services.routers.opnsense import OPNsenseDriver
from app.services.routers.ssh_transport import ParamikoTransport, RouterError
from app.utils.secret_box import SecretUnavailable, decrypt

log = logging.getLogger(__name__)

DRIVERS = {"mikrotik": MikroTikDriver, "opnsense": OPNsenseDriver}
AUTO_RETRY_AFTER = timedelta(minutes=5)

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _naive(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=None) if dt and dt.tzinfo else dt


def _transport_factory(target: RouterTarget, secret: str):
    return ParamikoTransport(target.host, target.port, target.username, target.auth_method, secret,
                             target.host_key_fingerprint)


# Tests replace this with a fake transport.
transport_factory = _transport_factory


@contextmanager
def _target_lock(target_id: int):
    with _locks_guard:
        lock = _locks.setdefault(target_id, threading.Lock())
    if not lock.acquire(timeout=120):
        raise RouterError("Otra operación sobre este router sigue en curso")
    try:
        yield
    finally:
        lock.release()


@contextmanager
def open_driver(db: Session, target: RouterTarget):
    try:
        secret = decrypt(target.secret_encrypted)
    except SecretUnavailable as exc:
        raise RouterError(str(exc), status="auth_failed") from exc
    transport = transport_factory(target, secret)
    try:
        if not target.host_key_fingerprint and transport.host_key_fingerprint:
            target.host_key_fingerprint = transport.host_key_fingerprint  # trust on first use
            db.commit()
        yield DRIVERS[target.vendor](transport)
    finally:
        transport.close()


def desired_for_peer(db: Session, peer: Peer, interface_name: str) -> DesiredTunnel:
    """Desired tunnel for a site, with the interface name the caller wants to use."""
    from app.services.policy_compiler import compile_client_allowed_ips
    from app.services.sync_service import refresh_revisions

    if not peer.is_enabled:
        raise RouterError("El sitio está deshabilitado en NetLoom; no se sincroniza")
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise RouterError("El servidor NetLoom todavía no está inicializado")
    refresh_revisions(db)
    db.refresh(peer)
    from app.services.overlay_service import server_view
    cfg = server_view(db, peer, cfg)  # extra overlays: their own key, endpoint and port
    warnings = []
    if peer.tunnel_mode == "full":
        warnings.append("El sitio está en túnel completo; en routers se instalan sólo las redes de NetLoom, "
                        "nunca la ruta por defecto.")
    return DesiredTunnel(
        peer_id=peer.id, peer_name=peer.name, interface=interface_name,
        private_key=peer.private_key, public_key=peer.public_key, address=peer.assigned_ip,
        server_public_key=cfg.public_key, preshared_key=peer.preshared_key,
        endpoint_host=cfg.endpoint, endpoint_port=cfg.listen_port,
        keepalive=peer.persistent_keepalive or 25,
        allowed_ips=compile_client_allowed_ips(db, peer.id, force_split=True),
        revision=peer.config_revision, warnings=warnings,
    ).validate()


def desired_for(db: Session, target: RouterTarget) -> DesiredTunnel:
    peer = db.query(Peer).filter(Peer.id == target.peer_id).first()
    if not peer:
        raise RouterError("El sitio asociado ya no existe")
    return desired_for_peer(db, peer, target.interface_name)


def _record(db: Session, target: RouterTarget, status: str, message: str, *, synced: bool = False,
            revision: int | None = None) -> None:
    now = _now()
    target.last_status = status
    target.last_message = message
    target.last_checked_at = now
    target.last_attempt_at = now
    if synced:
        target.last_synced_at = now
    if revision is not None:
        target.applied_revision = revision
        peer = target.peer
        if peer and peer.config_revision == revision:
            peer.applied_config_revision = revision
            peer.last_config_applied_at = now
            peer.last_config_downloaded_at = now
    db.commit()


def _fail(db: Session, target: RouterTarget, exc: RouterError) -> dict:
    _record(db, target, exc.status, str(exc))
    return {"ok": False, "status": exc.status, "message": str(exc)}


def _summary(inspection: Inspection) -> str:
    if inspection.in_sync:
        return "El router tiene la configuración actual"
    return "; ".join(inspection.differences)


def test_connection(db: Session, target: RouterTarget) -> dict:
    with _target_lock(target.id):
        try:
            with open_driver(db, target) as driver:
                identity = driver.identify()
        except RouterError as exc:
            return _fail(db, target, exc)
        target.last_checked_at = _now()
        if target.last_status in ("never", "unreachable", "auth_failed", "host_key_mismatch"):
            target.last_status = "connected"
        target.last_message = f"Conexión correcta: {identity}"
        db.commit()
        return {"ok": True, "status": target.last_status, "message": target.last_message,
                "identity": identity, "host_key_fingerprint": target.host_key_fingerprint}


def check(db: Session, target: RouterTarget) -> dict:
    with _target_lock(target.id):
        try:
            desired = desired_for(db, target)
            with open_driver(db, target) as driver:
                inspection = driver.inspect(desired)
        except RouterError as exc:
            return _fail(db, target, exc)
        if inspection.in_sync:
            _record(db, target, "in_sync", _summary(inspection), revision=desired.revision)
        else:
            _record(db, target, "drift" if inspection.deployed else "not_deployed", _summary(inspection))
        return {"ok": True, "status": target.last_status, "message": target.last_message,
                "revision": desired.revision, "warnings": desired.warnings, **inspection.as_dict()}


def preview(db: Session, target: RouterTarget, create: bool) -> dict:
    with _target_lock(target.id):
        try:
            desired = desired_for(db, target)
            with open_driver(db, target) as driver:
                if isinstance(driver, MikroTikDriver):
                    commands = [redact(c) for c in driver.plan(desired, driver.read_state(desired), create)]
                else:
                    inspection = driver.inspect(desired)
                    commands = [] if inspection.in_sync else driver.preview(desired, create)
        except RouterError as exc:
            return {"ok": False, "status": exc.status, "message": str(exc), "commands": []}
        return {"ok": True, "commands": commands, "revision": desired.revision, "warnings": desired.warnings}


def sync(db: Session, target: RouterTarget, create: bool, user_id: int | None = None) -> dict:
    from app.services.audit_service import log as audit_log

    with _target_lock(target.id):
        try:
            desired = desired_for(db, target)
            with open_driver(db, target) as driver:
                commands, inspection = driver.apply(desired, create)
        except RouterError as exc:
            result = _fail(db, target, exc)
            audit_log(db, "router.sync_failed", user_id=user_id, target_type="peer", target_id=target.peer_id,
                      details={"vendor": target.vendor, "deploy": create, "error": str(exc)})
            return result
        if inspection.in_sync:
            msg = "Sin cambios: el router ya estaba al día" if not commands else f"Aplicado ({len(commands)} cambios)"
            _record(db, target, "in_sync", msg, synced=True, revision=desired.revision)
        else:
            _record(db, target, "drift", "Aplicado, pero quedan diferencias: " + _summary(inspection), synced=True)
        audit_log(db, "router.deployed" if create else "router.synced", user_id=user_id, target_type="peer",
                  target_id=target.peer_id,
                  details={"vendor": target.vendor, "revision": desired.revision, "changes": len(commands)})
        return {"ok": inspection.in_sync, "status": target.last_status, "message": target.last_message,
                "commands": [redact(c) for c in commands], "revision": desired.revision,
                "warnings": desired.warnings, **inspection.as_dict()}


def is_outdated(target: RouterTarget) -> bool:
    peer = target.peer
    return bool(peer and peer.is_enabled and target.applied_revision != peer.config_revision)


def sync_outdated(db: Session, *, only_auto: bool, user_id: int | None = None, scope=None) -> list[dict]:
    """Sync every router whose applied revision is behind. Used by the button and the background loop."""
    from app.services.sync_service import refresh_revisions

    refresh_revisions(db)
    results = []
    now = _naive(_now())
    from app.services.tenancy import scoped

    for target in scoped(db.query(RouterTarget), RouterTarget, scope).all():
        if only_auto and not target.auto_sync:
            continue
        if not target.applied_revision and target.last_status in ("never", "not_deployed"):
            continue  # never deployed: deploying is always an explicit operator action
        if not is_outdated(target):
            continue
        if only_auto and target.last_status not in ("in_sync", "drift") and target.last_attempt_at \
                and now - _naive(target.last_attempt_at) < AUTO_RETRY_AFTER:
            continue  # back off after a failure
        result = sync(db, target, create=False, user_id=user_id)
        results.append({"router_id": target.id, "peer_id": target.peer_id, **result})
    return results


def auto_sync_tick(session_factory) -> None:
    with session_factory() as db:
        try:
            results = sync_outdated(db, only_auto=True)
        except Exception:  # noqa: BLE001 - the loop must survive
            log.exception("Router auto-sync failed")
            return
        if results:
            from app.services.connection_log_service import log_connection
            ok = sum(1 for r in results if r["ok"])
            log_connection(db, "routers_synced", f"Routers sincronizados automáticamente: {ok}/{len(results)}",
                           details={"results": [{k: r[k] for k in ("router_id", "peer_id", "status", "message")}
                                                for r in results]})
