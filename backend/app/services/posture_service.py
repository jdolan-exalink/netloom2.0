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
