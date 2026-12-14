"""Device posture (docs/CLIENT_API.md, "Device posture").

People's devices report their security state in the heartbeat; the hub compares it with the
server's requirements. In "enforce" mode a device that fails, or never reported, is in
quarantine: only the remediation networks of its organization. The report is the device's own
word: this guards against carelessness, not against a modified client.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

OK, FAILING, UNKNOWN = "ok", "failing", "unknown"
WARN, ENFORCE = "warn", "enforce"
MODES = (WARN, ENFORCE)
PLATFORMS = ("windows", "macos", "linux", "android", "ios")
STALE_AFTER = timedelta(hours=24)
VERSION_RE = re.compile(r"^\d+(\.\d+)*$")


def _missing(value) -> bool:
    return value is None


def _version(text) -> tuple[int, ...] | None:
    if not isinstance(text, str) or not VERSION_RE.match(text.strip()):
        return None
    return tuple(int(part) for part in text.strip().split("."))


def min_os(cfg) -> dict[str, str]:
    try:
        data = json.loads(cfg.posture_min_os or "{}")
    except (TypeError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k in PLATFORMS and isinstance(v, str) and v}


def _version_ok(have: tuple[int, ...], need: tuple[int, ...]) -> bool:
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) >= need + (0,) * (width - len(need))


def evaluate(cfg, report: dict | None, reported_at: datetime | None, now: datetime) -> tuple[str, list[dict]]:
    """``(status, failures)`` for a report under the server's requirements."""
    if not report or reported_at is None or now - reported_at > STALE_AFTER:
        return UNKNOWN, []
    failures: list[dict] = []
    platform = report.get("os")
    need = min_os(cfg).get(platform) if isinstance(platform, str) else None
    if need:
        have = _version(report.get("os_version"))
        if have is None:
            failures.append({"check": "os_version", "message": f"Versión de {platform}: sin dato (mínimo {need})"})
        elif not _version_ok(have, _version(need) or ()):
            failures.append({"check": "os_version",
                             "message": f"{platform} {report.get('os_version')} es anterior al mínimo {need}"})
    if cfg.posture_disk_encryption:
        value = report.get("disk_encrypted")
        if value is not True:
            failures.append({"check": "disk_encrypted",
                             "message": "Disco cifrado: sin dato" if _missing(value) else "El disco no está cifrado"})
    if cfg.posture_antivirus:
        enabled, current = report.get("antivirus_enabled"), report.get("antivirus_up_to_date")
        if enabled is not True or current is not True:
            if _missing(enabled) or (enabled is True and _missing(current)):
                message = "Antivirus: sin dato"
            elif enabled is not True:
                message = "El antivirus está apagado"
            else:
                message = "El antivirus no está actualizado"
            failures.append({"check": "antivirus", "message": message})
    if cfg.posture_firewall:
        value = report.get("firewall_enabled")
        if value is not True:
            failures.append({"check": "firewall",
                             "message": "Firewall del sistema: sin dato" if _missing(value) else "El firewall del sistema está apagado"})
    return (FAILING if failures else OK), failures


def applies(peer) -> bool:
    """Posture is about people's devices; sites, routers and exempt devices are not evaluated."""
    return peer.peer_type == "roadwarrior" and not peer.posture_exempt


def quarantined(cfg, peer) -> bool:
    return bool(cfg is not None and cfg.posture_mode == ENFORCE and applies(peer)
                and peer.posture_status != OK)


def _utcnow() -> datetime:
    from datetime import timezone
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the DateTime columns


def _report(peer) -> dict | None:
    try:
        return json.loads(peer.posture_report) if peer.posture_report else None
    except ValueError:
        return None


def _reported_at(peer) -> datetime | None:
    at = peer.posture_reported_at
    return at.replace(tzinfo=None) if at is not None and at.tzinfo is not None else at


def refresh(db, peers=None, now: datetime | None = None, apply: bool = True) -> list[int]:
    """Re-evaluate people's devices (all of them by default) and store the result. On changes:
    audit each one and re-apply permissions once (routes, hub firewall, mesh). Returns the ids
    that changed."""
    from app.models.peer import Peer
    from app.models.server_config import ServerConfig
    from app.services.audit_service import log as audit_log

    now = now or _utcnow()
    cfg = db.query(ServerConfig).first()
    if cfg is None:
        return []
    if peers is None:
        peers = db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None)).all()
    changed = []
    for peer in peers:
        if peer.peer_type != "roadwarrior":
            continue
        status, failures = evaluate(cfg, _report(peer), _reported_at(peer), now)
        encoded = json.dumps(failures, ensure_ascii=False) if failures else None
        if peer.posture_status == status and peer.posture_failures == encoded:
            continue
        changed.append((peer, peer.posture_status))
        peer.posture_status, peer.posture_failures = status, encoded
    db.commit()
    for peer, before in changed:
        audit_log(db, "device.posture_changed", target_type="peer", target_id=peer.id,
                  details={"from": before, "to": peer.posture_status,
                           "failures": [f["check"] for f in json.loads(peer.posture_failures or "[]")]})
    if changed and apply:
        apply_changes(db)
    return [p.id for p, _ in changed]


def apply_changes(db) -> None:
    """Routes, hub firewall and mesh follow the new state; a failure is logged (the next apply
    picks the saved state up)."""
    import logging

    from app.services import sync_service
    try:
        sync_service.apply_permission_changes(db)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Posture changed; applying permissions failed")


def record(db, peer, report: dict, now: datetime | None = None) -> bool:
    """Store a device's report from its heartbeat and re-evaluate it. True if its state changed."""
    now = now or _utcnow()
    peer.posture_report = json.dumps(report, sort_keys=True)
    peer.posture_reported_at = now
    db.commit()
    return bool(refresh(db, [peer], now))


def sweep(db, now: datetime | None = None) -> list[int]:
    """Reports older than STALE_AFTER become "unknown" (called by the alert loop)."""
    from app.models.peer import Peer

    now = now or _utcnow()
    stale = db.query(Peer).filter(
        Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None), Peer.posture_status != UNKNOWN,
        Peer.posture_reported_at.isnot(None), Peer.posture_reported_at < now - STALE_AFTER,
    ).all()
    return refresh(db, stale, now) if stale else []


def remediation_cidrs(db, org_id) -> set[str]:
    """Networks of the organization that devices in quarantine may still reach."""
    from app.models.network import Network

    return {n.subnet for n in db.query(Network).filter(Network.remediation == True,  # noqa: E712
                                                       Network.org_id == org_id).all()}


def failures_of(peer) -> list[dict]:
    try:
        return json.loads(peer.posture_failures or "[]")
    except ValueError:
        return []


def alerting(cfg, peer) -> bool:
    """Open a ``device_posture`` alert: failing in either mode; unknown only when enforced (then
    it is in quarantine). In warn mode a client that does not report raises nothing."""
    if cfg is None or not applies(peer):
        return False
    if peer.posture_status == FAILING:
        return True
    return cfg.posture_mode == ENFORCE and peer.posture_status != OK
