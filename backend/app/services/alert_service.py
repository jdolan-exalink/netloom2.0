"""In-app alerts.

`evaluate(state)` is a pure function: given a snapshot of the system it returns the alerts
that should be open right now. `reconcile()` opens the new ones and resolves the ones whose
condition went away. `run_once()` does collect → evaluate → reconcile and is called by the
background loop in app.main every `settings.alert_interval` seconds.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models.alert import Alert

logger = logging.getLogger(__name__)

SITE_OFFLINE_AFTER = timedelta(minutes=5)
DRIFT_GRACE = timedelta(minutes=10)
TLS_WARN_BEFORE = timedelta(days=14)
DISK_MIN_FREE = 0.10
DISK_CRITICAL_FREE = 0.05
BACKUP_MAX_AGE = timedelta(days=7)
AUTO_BACKUP_MAX_SILENCE = timedelta(hours=48)

SEVERITIES = ("info", "warning", "critical")


def utcnow() -> datetime:
    """Naive UTC, like every DateTime column in the database."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class PeerState:
    id: int
    name: str
    peer_type: str
    enabled: bool
    last_handshake: datetime | None = None  # from `wg show`; None = never / unknown
    config_revision: int = 0
    applied_revision: int | None = None
    downloaded: bool = False  # the device fetched its config at least once
    revision_changed_at: datetime | None = None  # when its current revision was created
    approval_pending: bool = False  # a new device or a new key waits for an admin
    posture_alert: bool = False  # fails the device posture requirements (posture_service.alerting)
    posture_quarantined: bool = False


@dataclass
class SystemState:
    now: datetime
    peers: list[PeerState] = field(default_factory=list)
    wg_up: bool | None = None  # None = unknown / not checked
    # Enabled extra overlays (wg1, ...): interface → up (True), down (False), unknown (None).
    overlays_up: dict[str, bool | None] = field(default_factory=dict)
    overlay_names: dict[str, str] = field(default_factory=dict)  # interface → network name
    apply_error: str | None = None
    tls_cert_path: str | None = None
    tls_not_after: datetime | None = None
    data_dir: str | None = None
    disk_free_ratio: float | None = None
    last_backup_at: datetime | None = None
    installed_at: datetime | None = None
    directory_sync_error: str | None = None  # last AD directory sync error, while the sync is on
    mdm_failures: list = field(default_factory=list)  # (id, name, error): MDM/EDR integrations not syncing
    failovers: list = field(default_factory=list)  # failover_service.Failover: networks on their backup site
    track_backups: bool = True  # False on PostgreSQL: backups are pg_dump, outside NetLoom's view
    # Automatic daily backups (None when disabled/unsupported): the newest attempt's error, and
    # seconds since the last success (or since the scheduler was enabled, if none yet).
    auto_backup_error: str | None = None
    auto_backup_silence: float | None = None


@dataclass(frozen=True)
class DesiredAlert:
    key: str
    kind: str
    severity: str
    message: str
    subject: str | None = None
    subject_id: int | None = None
    org_id: int | None = None  # None: the organization of the subject device (or Default)


def _ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 120:
        return f"{minutes} min"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h"
    return f"{hours // 24} días"


def evaluate(state: SystemState) -> list[DesiredAlert]:
    """Pure: the alerts that should be open for this snapshot."""
    now = state.now
    out: list[DesiredAlert] = []

    if state.directory_sync_error:
        out.append(DesiredAlert(
            key="directory_sync_failed", kind="directory_sync_failed", severity="warning",
            subject="Active Directory", message=f"La sincronización con el directorio falló: {state.directory_sync_error}",
        ))

    for iid, name, error in state.mdm_failures:
        out.append(DesiredAlert(
            key=f"mdm_sync_failed:{iid}", kind="mdm_sync_failed", severity="warning", subject=name,
            message=(f"La integración MDM/EDR {name} no sincroniza: {error}. Si sigue así, sus equipos "
                     "dejan de contar como gestionados a los 3 días."),
        ))

    for f in state.failovers:
        out.append(DesiredAlert(
            key=f"route_failover:{f.network_id}", kind="route_failover", severity="warning",
            subject=f.network, subject_id=f.network_id, org_id=f.org_id,
            message=f"La red «{f.network}» usa el sitio de respaldo «{f.active}» porque «{f.primary}» no tiene conexión",
        ))

    for p in state.peers:
        if p.approval_pending and p.peer_type != "server":  # disabled while it waits: check first
            out.append(DesiredAlert(
                key=f"device_pending:{p.id}", kind="device_pending", severity="warning",
                subject=p.name, subject_id=p.id,
                message=f"«{p.name}» espera aprobación",
            ))
        if p.posture_alert:
            out.append(DesiredAlert(
                key=f"device_posture:{p.id}", kind="device_posture", severity="warning",
                subject=p.name, subject_id=p.id,
                message=(f"«{p.name}» está en cuarentena: no cumple los requisitos de seguridad" if p.posture_quarantined
                         else f"«{p.name}» no cumple los requisitos de seguridad"),
            ))
        if not p.enabled or p.peer_type == "server":
            continue
        # Sites (branch offices) that were connected and stopped handshaking.
        if p.peer_type == "branch_office" and p.last_handshake is not None:
            gone = now - p.last_handshake
            if gone > SITE_OFFLINE_AFTER:
                out.append(DesiredAlert(
                    key=f"site_offline:{p.id}", kind="site_offline", severity="warning",
                    subject=p.name, subject_id=p.id,
                    message=f"El sitio «{p.name}» no tiene conexión hace {_ago(gone)}",
                ))
        # Config drift: the device has an older revision than the current one for too long.
        # Never-downloaded devices are "pending" by design, not drift.
        behind = (p.applied_revision is not None and p.applied_revision < p.config_revision) or (
            p.applied_revision is None and p.downloaded and p.config_revision > 0
        )
        if behind:
            since = p.revision_changed_at
            if since is None or now - since > DRIFT_GRACE:
                applied = "ninguna" if p.applied_revision is None else str(p.applied_revision)
                out.append(DesiredAlert(
                    key=f"config_drift:{p.id}", kind="config_drift", severity="warning",
                    subject=p.name, subject_id=p.id,
                    message=f"«{p.name}» no aplicó la configuración actual (aplicada: {applied}, actual: {p.config_revision})",
                ))

    if state.wg_up is False:
        out.append(DesiredAlert(
            key="wg_down", kind="wg_down", severity="critical", subject=settings.wg_interface,
            message=f"La interfaz WireGuard {settings.wg_interface} está caída",
        ))
    for iface, up in sorted(state.overlays_up.items()):
        if up is False:
            name = state.overlay_names.get(iface)
            network = f" (red «{name}»)" if name else ""
            out.append(DesiredAlert(
                key=f"wg_down:{iface}", kind="wg_down", severity="critical", subject=iface,
                message=f"La interfaz WireGuard {iface}{network} está caída",
            ))
    if state.apply_error:
        out.append(DesiredAlert(
            key="apply_error", kind="apply_error", severity="critical", subject=settings.wg_interface,
            message=f"No se pudo aplicar la configuración de WireGuard: {state.apply_error[:300]}",
        ))

    if state.tls_not_after is not None:
        left = state.tls_not_after - now
        if left <= timedelta(0):
            out.append(DesiredAlert(
                key="tls_expiring", kind="tls_expiring", severity="critical", subject=state.tls_cert_path,
                message="El certificado TLS está vencido",
            ))
        elif left < TLS_WARN_BEFORE:
            out.append(DesiredAlert(
                key="tls_expiring", kind="tls_expiring", severity="warning", subject=state.tls_cert_path,
                message=f"El certificado TLS vence en {max(1, left.days)} días",
            ))

    if state.disk_free_ratio is not None and state.disk_free_ratio < DISK_MIN_FREE:
        pct = round(state.disk_free_ratio * 100, 1)
        out.append(DesiredAlert(
            key="disk_low", kind="disk_low",
            severity="critical" if state.disk_free_ratio < DISK_CRITICAL_FREE else "warning",
            subject=state.data_dir,
            message=f"Queda {pct}% de disco libre en el directorio de datos",
        ))

    if not state.track_backups:
        pass
    elif state.last_backup_at is not None:
        age = now - state.last_backup_at
        if age > BACKUP_MAX_AGE:
            out.append(DesiredAlert(
                key="backup_stale", kind="backup_stale", severity="warning",
                message=f"La última copia de seguridad tiene {_ago(age)}",
            ))
    elif state.installed_at is not None and now - state.installed_at > BACKUP_MAX_AGE:
        out.append(DesiredAlert(
            key="backup_stale", kind="backup_stale", severity="warning",
            message="Nunca se hizo una copia de seguridad",
        ))

    out.extend(_auto_backup_alerts(state))
    return out


def _auto_backup_alerts(state: SystemState) -> list[DesiredAlert]:
    """One `backup_failed` alert when the newest automatic backup failed or none succeeded in 48 h."""
    silent = state.auto_backup_silence is not None and state.auto_backup_silence > AUTO_BACKUP_MAX_SILENCE.total_seconds()
    if state.auto_backup_error:
        return [DesiredAlert(
            key="backup_failed", kind="backup_failed", severity="critical" if silent else "warning",
            message=f"Falló la copia de seguridad automática: {state.auto_backup_error[:300]}",
        )]
    if silent:
        return [DesiredAlert(
            key="backup_failed", kind="backup_failed", severity="warning",
            message=f"No hubo copia de seguridad automática en {_ago(timedelta(seconds=state.auto_backup_silence))}",
        )]
    return []


# ─── State collection ─────────────────────────────────────────────────────────

# Interfaces seen up by this process. See watched_state().
_seen_up: set[str] = set()


def watched_state(iface: str, conf_path: str | Path) -> bool | None:
    """Interface state for the wg_down alert, without false positives.

    `is_interface_up()` used to be the source: any non-zero exit of `wg show` meant "down",
    so hosts without WireGuard (dev/test machines with wireguard-tools but no interface, a
    container without NET_ADMIN, a non-root process) had a permanent wg_down alert. Now:

    * no `wg` binary, or not allowed to query → unknown (no alert);
    * up → up, and remembered;
    * absent/down → down only if this hub runs that interface: it was up earlier in this
      process, or its config file exists (NetLoom writes it on every apply, so a real hub
      whose interface failed to come up at boot still alerts). Otherwise unknown.
    """
    from app.services import wg_service

    try:
        up = wg_service.interface_state(iface)
    except Exception:  # noqa: BLE001
        return None
    if up:
        _seen_up.add(iface)
        return True
    if up is None:
        return None
    return False if iface in _seen_up or Path(conf_path).exists() else None



def _cert_not_after(path: str) -> datetime | None:
    try:
        from cryptography import x509

        cert = x509.load_pem_x509_certificate(Path(path).read_bytes())
    except Exception:
        return None
    try:
        return cert.not_valid_after_utc.replace(tzinfo=None)
    except AttributeError:  # cryptography < 42
        return cert.not_valid_after


def collect_state(db: Session, now: datetime | None = None) -> SystemState:
    from app.models.config_revision import ConfigRevision
    from app.models.peer import Peer
    from app.models.server_config import ServerConfig
    from app.services import backup_service, wg_service

    now = now or utcnow()
    statuses = wg_service.get_peer_statuses()

    revision_times = dict(
        db.query(ConfigRevision.revision_number, func.max(ConfigRevision.created_at))
        .group_by(ConfigRevision.revision_number).all()
    )
    from app.services import posture_service
    cfg_now = db.query(ServerConfig).first()
    peers = []
    for p in db.query(Peer).filter(Peer.peer_type != "server").all():
        st = statuses.get(p.public_key)
        hs = (
            datetime.fromtimestamp(st.last_handshake, timezone.utc).replace(tzinfo=None)
            if st and st.last_handshake > 0 else None
        )
        peers.append(PeerState(
            id=p.id, name=p.name, peer_type=p.peer_type, enabled=bool(p.is_enabled), last_handshake=hs,
            config_revision=p.config_revision or 0, applied_revision=p.applied_config_revision,
            downloaded=p.last_config_downloaded_at is not None,
            revision_changed_at=revision_times.get(p.config_revision),
            approval_pending=p.revoked_at is None and (p.approval_status == "pending" or bool(p.pending_public_key)),
            posture_alert=p.revoked_at is None and posture_service.alerting(cfg_now, p),
            posture_quarantined=posture_service.quarantined(cfg_now, p),
        ))

    data_dir = str(Path(settings.db_path).resolve().parent)
    free = None
    try:
        usage = shutil.disk_usage(data_dir)
        free = usage.free / usage.total if usage.total else None
    except OSError:
        pass

    backup_ts = backup_service.last_backup_at()
    auto_error, auto_silence = backup_service.auto_alert_state(now.replace(tzinfo=timezone.utc).timestamp())
    cfg = db.query(ServerConfig).first()
    wg_up = watched_state(settings.wg_interface, settings.wg_config_file)
    overlays_up, overlay_names = {}, {}
    from app.models.overlay import Overlay
    from app.services.overlay_service import config_path
    for ov in db.query(Overlay).filter(Overlay.enabled == True).order_by(Overlay.id).all():  # noqa: E712
        overlays_up[ov.interface_name] = watched_state(ov.interface_name, config_path(ov.interface_name))
        overlay_names[ov.interface_name] = ov.name

    from app.services import directory_sync_service, failover_service, mdm_service
    return SystemState(
        now=now,
        peers=peers,
        directory_sync_error=directory_sync_service.last_error(db),
        mdm_failures=[(i.id, i.name, i.last_error) for i in mdm_service.failing(db, now)],
        failovers=failover_service.active(db),
        wg_up=wg_up,
        overlays_up=overlays_up,
        overlay_names=overlay_names,
        apply_error=wg_service.last_apply_error,
        tls_cert_path=settings.tls_cert_path if settings.tls_enabled else None,
        tls_not_after=_cert_not_after(settings.tls_cert_path) if settings.tls_enabled else None,
        data_dir=data_dir,
        disk_free_ratio=free,
        last_backup_at=datetime.fromtimestamp(backup_ts, timezone.utc).replace(tzinfo=None) if backup_ts else None,
        installed_at=cfg.created_at if cfg else None,
        track_backups=backup_service.supported(),
        auto_backup_error=auto_error,
        auto_backup_silence=auto_silence,
    )


# ─── Reconcile ────────────────────────────────────────────────────────────────


def open_alerts(db: Session) -> list[Alert]:
    return db.query(Alert).filter(Alert.resolved_at.is_(None)).order_by(Alert.created_at.desc(), Alert.id.desc()).all()


def _org_of_subject(db: Session, peer_id: int | None) -> int:
    """Device alerts belong to the device's organization; system-wide ones to Default."""
    from app.models.organization import DEFAULT_ORG_ID
    from app.models.peer import Peer

    peer = db.get(Peer, peer_id) if peer_id is not None else None
    return peer.org_id if peer is not None and peer.org_id else DEFAULT_ORG_ID


def scope_alerts(query, scope):
    """Organization admins see their devices' alerts; system-wide alerts are for superadmins."""
    if scope is None:
        return query
    if scope.org_id is not None:
        query = query.filter(Alert.org_id == scope.org_id)
    if not scope.is_superadmin:
        query = query.filter(Alert.subject_id.isnot(None))
    return query


def reconcile(db: Session, desired: list[DesiredAlert], now: datetime | None = None) -> tuple[list[Alert], list[Alert]]:
    """Open alerts for new conditions and resolve those that disappeared. Returns (opened, resolved)."""
    now = now or utcnow()
    current = {a.key: a for a in open_alerts(db)}
    wanted = {d.key: d for d in desired}
    opened: list[Alert] = []
    resolved: list[Alert] = []

    for key, d in wanted.items():
        existing = current.get(key)
        if existing:
            # Same condition: keep the alert (and its acknowledgement) but refresh the text/severity.
            existing.message = d.message
            existing.subject = d.subject
            if existing.severity != d.severity:
                existing.severity = d.severity
                existing.acknowledged_at = None  # escalation/de-escalation deserves a new look
                existing.acknowledged_by = None
            continue
        alert = Alert(key=key, kind=d.kind, severity=d.severity, subject=d.subject, subject_id=d.subject_id,
                      message=d.message, created_at=now, org_id=d.org_id or _org_of_subject(db, d.subject_id))
        db.add(alert)
        opened.append(alert)

    for key, alert in current.items():
        if key not in wanted:
            alert.resolved_at = now
            resolved.append(alert)

    db.commit()
    for a in opened + resolved:
        notify("opened" if a in opened else "resolved", a)
    return opened, resolved


def acknowledge(db: Session, alert: Alert, user_id: int, now: datetime | None = None) -> Alert:
    if alert.acknowledged_at is None:
        alert.acknowledged_at = now or utcnow()
        alert.acknowledged_by = user_id
        db.commit()
        db.refresh(alert)
    return alert


def run_once(db: Session, now: datetime | None = None) -> tuple[list[Alert], list[Alert]]:
    state = collect_state(db, now)
    return reconcile(db, evaluate(state), state.now)


# ─── Webhook ──────────────────────────────────────────────────────────────────


def alert_payload(event: str, a: Alert) -> dict:
    def iso(dt: datetime | None) -> str | None:
        return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None

    return {
        "event": event, "id": a.id, "key": a.key, "kind": a.kind, "severity": a.severity,
        "subject": a.subject, "subject_id": a.subject_id, "message": a.message,
        "created_at": iso(a.created_at), "resolved_at": iso(a.resolved_at), "source": "netloom",
    }


def _post(url: str, payload: dict) -> None:
    try:
        import httpx

        httpx.post(url, content=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=5)
    except Exception as exc:  # best-effort: never let a webhook break the loop
        logger.warning("Alert webhook failed: %s", exc)


def notify(event: str, alert: Alert) -> None:
    url = settings.alert_webhook_url
    if not url:
        return
    threading.Thread(target=_post, args=(url, alert_payload(event, alert)), daemon=True).start()
