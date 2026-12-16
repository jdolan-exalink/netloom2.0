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

from app.services import posture_requirements as _requirements
from app.services.posture_requirements import (  # noqa: F401  re-exported
    Source, clean_location, clean_network, clean_processes, needs_source,
)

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


def clean_min_os(value: dict | None) -> dict[str, str]:
    """Validate a ``{platform: "10.0.19045"}`` map; an empty version means no minimum."""
    out = {}
    for platform, version in (value or {}).items():
        if platform not in PLATFORMS:
            raise ValueError(f"Plataforma desconocida: {platform}")
        version = (version or "").strip()
        if version and not VERSION_RE.match(version):
            raise ValueError(f"Versión inválida para {platform}: usá números separados por puntos")
        if version:
            out[platform] = version
    return out


def _version_ok(have: tuple[int, ...], need: tuple[int, ...]) -> bool:
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) >= need + (0,) * (width - len(need))


def evaluate(cfg, report: dict | None, reported_at: datetime | None, now: datetime,
             managed: list[dict] | None = None, source: Source | None = None) -> tuple[str, list[dict]]:
    """``(status, failures)`` for a report under the server's requirements. ``managed``: what the
    MDM/EDR integrations say about the device (mdm_service.verdicts). ``source``: its public IP
    and country, for location and network requirements (posture_requirements)."""
    if not report or reported_at is None or now - reported_at > STALE_AFTER:
        return UNKNOWN, []
    failures: list[dict] = []
    platform = report.get("os")
    minimums = min_os(cfg)
    need = minimums.get(platform) if isinstance(platform, str) else None
    if minimums and not isinstance(platform, str):
        failures.append({"check": "os_version", "message": "Sistema: sin dato (hay versiones mínimas)"})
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
    if getattr(cfg, "posture_managed", False) and managed is not None:  # None: no enabled integration
        failure = _managed_failure(report, managed)
        if failure:
            failures.append({"check": "managed", "message": failure})
    failures.extend(_requirements.failures(cfg, report, source))
    return (FAILING if failures else OK), failures


def _managed_failure(report: dict, managed: list[dict]) -> str | None:
    from app.services import mdm_service
    if any(v.get("compliant") for v in managed):
        return None
    if managed:
        v = managed[0]
        return f"{v['integration']}: no cumple ({v.get('detail') or 'sin detalle'})"
    if not mdm_service.has_identity(report):
        return "Sin nombre ni número de serie para buscarlo en el MDM/EDR"
    return "No figura en ningún MDM/EDR"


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


def check_results(peer) -> dict[str, dict]:
    """What each per-rule posture check made of the device: ``{"<id>": {"status", "failures"}}``."""
    try:
        data = json.loads(peer.posture_check_results or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def failed_checks(peer, check_ids) -> list[int]:
    """The checks among ``check_ids`` the device does not pass (none when posture does not apply
    to it). A check without a stored result does not pass."""
    if not check_ids or not applies(peer):
        return []
    results = check_results(peer)
    return sorted(cid for cid in check_ids if (results.get(str(cid)) or {}).get("status") != OK)


def evaluate_checks(checks, report, reported_at, now, managed=None, source=None) -> dict[str, dict]:
    """Per-rule checks under the same rules as the global requirements (``evaluate``)."""
    out = {}
    for check in checks:
        status, failures = evaluate(check, report, reported_at, now, managed=managed, source=source)
        out[str(check.id)] = {"status": status, "failures": failures}
    return out


def source_of(peer, now: datetime | None = None) -> Source:
    """Where the device's traffic comes from: its public IP (peers.public_ip) and that IP's country.
    An address last seen more than ``public_ip_fresh`` ago is unknown (reason "stale"): the device
    may be somewhere else by now."""
    from app.services import geoip_service
    ip = getattr(peer, "public_ip", None)
    at = _naive(getattr(peer, "public_ip_at", None))
    if ip and (at is None or (now or _utcnow()) - at > public_ip_fresh()):
        return Source(ip, None, "stale")
    country, reason = geoip_service.lookup(ip)
    return Source(ip, country, reason)


def _checks_by_org(db) -> dict[int, list]:
    from app.models.posture_check import PostureCheck
    out: dict[int, list] = {}
    for check in db.query(PostureCheck).order_by(PostureCheck.id).all():
        out.setdefault(check.org_id, []).append(check)
    return out


def refresh(db, peers=None, now: datetime | None = None, apply: bool = True) -> list[int]:
    """Re-evaluate people's devices (all of them by default) and store the result, the global
    requirements and every per-rule check of the device's organization. On changes: audit each
    one and re-apply permissions once (routes, hub firewall, mesh). Returns the ids whose global
    status changed."""
    from app.models.peer import Peer
    from app.models.server_config import ServerConfig
    from app.services.audit_service import log as audit_log

    now = now or _utcnow()
    cfg = db.query(ServerConfig).first()
    if cfg is None:
        return []
    if peers is None:
        peers = db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None)).all()
    checks = _checks_by_org(db)
    linked = _linked_check_ids(db) if checks else set()
    changed = []
    checks_changed = []
    access_changed = False  # warn mode, or failing -> failing: nothing to re-apply
    managed_active = False
    if getattr(cfg, "posture_managed", False) or any(c.managed for cs in checks.values() for c in cs):
        from app.services import mdm_service
        managed_active = mdm_service.requirement_active(db)
    for peer in peers:
        if peer.peer_type != "roadwarrior":
            continue
        report = _report(peer)
        managed = None
        if managed_active:
            from app.services import mdm_service
            managed = mdm_service.verdicts(db, report, now)
        status, failures = evaluate(cfg, report, _reported_at(peer), now, managed=managed)
        encoded = json.dumps(failures, ensure_ascii=False) if failures else None
        org_checks = checks.get(peer.org_id, [])
        source = source_of(peer, now) if any(needs_source(c) for c in org_checks) else None
        results = evaluate_checks(org_checks, report, _reported_at(peer), now, managed=managed, source=source)
        if results != check_results(peer):
            before_failing = _failing_ids(check_results(peer))
            peer.posture_check_results = json.dumps(results, ensure_ascii=False) if results else None
            checks_changed.append((peer, before_failing))
            # Per-rule checks apply whatever the global mode is; exempt devices are not evaluated.
            # Only checks some rule requires change what the device may reach.
            flipped = set(before_failing) ^ set(_failing_ids(results))
            access_changed = access_changed or (applies(peer) and bool(flipped & linked))
        if peer.posture_status == status and peer.posture_failures == encoded:
            continue
        was_quarantined = quarantined(cfg, peer)
        changed.append((peer, peer.posture_status))
        peer.posture_status, peer.posture_failures = status, encoded
        access_changed = access_changed or was_quarantined != quarantined(cfg, peer)
    if changed or checks_changed:
        db.commit()
    for peer, before in changed:
        audit_log(db, "device.posture_changed", target_type="peer", target_id=peer.id,
                  details={"from": before, "to": peer.posture_status,
                           "failures": [f["check"] for f in json.loads(peer.posture_failures or "[]")]})
    for peer, before_failing in checks_changed:
        after = _failing_ids(check_results(peer))
        if after != before_failing:
            audit_log(db, "device.posture_checks_changed", target_type="peer", target_id=peer.id,
                      details={"failing_before": before_failing, "failing_now": after})
    if access_changed and apply:
        apply_changes(db)
    return [p.id for p, _ in changed]


def _linked_check_ids(db) -> set[int]:
    """Checks at least one rule requires."""
    from app.models.posture_check import group_network_access_posture_checks, policy_posture_checks
    out: set[int] = set()
    for table in (policy_posture_checks, group_network_access_posture_checks):
        out.update(r[0] for r in db.query(table.c.posture_check_id).distinct().all())
    return out


def _failing_ids(results: dict) -> list[int]:
    return sorted(int(k) for k, v in results.items() if (v or {}).get("status") != OK)


def apply_changes(db) -> None:
    """Routes, hub firewall and mesh follow the new state; a failure is logged (the next apply
    picks the saved state up)."""
    import logging

    from app.services import sync_service
    try:
        sync_service.apply_permission_changes(db)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Posture changed; applying permissions failed")


REFRESH_EVERY = timedelta(hours=1)  # an unchanged report re-stamps its time this often


def stage(peer, report: dict, now: datetime | None = None) -> bool:
    """Put a heartbeat's report on the device without committing (the heartbeat commits once).
    Returns True when it must be evaluated: a different report, never evaluated, marked unknown,
    or the previous report had gone stale (the device is back after more than 24 h: the same
    report must lift what the sweep set). An unchanged report only re-stamps its time once an
    hour (the stale window is 24 h)."""
    now = now or _utcnow()
    encoded = json.dumps(report, sort_keys=True)
    at = _reported_at(peer)
    if encoded != peer.posture_report:
        peer.posture_report, peer.posture_reported_at = encoded, now
        return True
    was_stale = at is None or now - at > STALE_AFTER
    if at is None or now - at >= REFRESH_EVERY:
        peer.posture_reported_at = now
    return peer.posture_status in (None, UNKNOWN) or was_stale


WG_CLASS = ("wireguard", "relay")  # seen by the hub itself: the WireGuard endpoint or the TLS relay's peer


def _tick() -> timedelta:
    from app.config import settings
    return timedelta(seconds=max(15, settings.alert_interval))  # the alert loop's period


def wg_restamp() -> timedelta:
    """An unchanged public IP is re-stamped this often (5 alert ticks: 5 min by default)."""
    return 5 * _tick()


def wg_fresh() -> timedelta:
    """A WireGuard/relay address seen this recently wins over the heartbeat's (15 min by default)."""
    return 15 * _tick()


def public_ip_fresh() -> timedelta:
    """Older than this the public IP is unknown ("stale"): 30 min by default, never less than two
    WireGuard windows, so a device online over WireGuard or sending heartbeats never goes stale."""
    return max(timedelta(minutes=30), 2 * wg_fresh())


def _naive(at):
    return at.replace(tzinfo=None) if at is not None and at.tzinfo is not None else at


def note_public_ip(peer, text: str | None, source: str, now: datetime, exclude=()) -> bool:
    """Store the device's public source IP: ``source`` is "wireguard" (endpoint in ``wg show``),
    "relay" (the TCP peer of the WireGuard-over-TLS relay) or "api" (a heartbeat). Private, CGNAT and
    loopback addresses are ignored, and so are those in ``exclude`` (tunnel_networks: the request
    came through the tunnel). An address the hub saw itself (WireGuard, relay) in the last
    ``wg_fresh`` wins over the heartbeat's, which the user controls; and a heartbeat does not switch
    IP family while the stored address is fresh, so a dual-stack device does not flip between its
    v4 and v6 addresses. Returns True when location/network checks must be evaluated again: the
    IP changed, or a stale one was seen again."""
    import ipaddress

    from app.services import geoip_service

    ip = geoip_service.public_ip(text, exclude)
    if ip is None:
        return False
    at = _naive(peer.public_ip_at)
    age = now - at if at is not None else None
    was_stale = age is None or age > public_ip_fresh()
    if ip == peer.public_ip:
        upgrade = source in WG_CLASS and peer.public_ip_source not in WG_CLASS
        if age is None or age >= wg_restamp() or upgrade:
            if source in WG_CLASS or peer.public_ip_source not in WG_CLASS:
                peer.public_ip_source = source
            peer.public_ip_at = now
        return was_stale
    if source == "api" and age is not None:
        if peer.public_ip_source in WG_CLASS and age < wg_fresh():
            return False
        if peer.public_ip and not was_stale and \
                ipaddress.ip_address(ip).version != ipaddress.ip_address(peer.public_ip).version:
            return False
    peer.public_ip, peer.public_ip_source, peer.public_ip_at = ip, source, now
    return True


def processes_to_report(db, peer) -> list[str]:
    """The processes the app must report as running or not (GET /config, posture.processes): what
    the checks of its organization ask on its platform (the last report's ``os``, else the one the
    hub detected; every platform when neither is known)."""
    from app.models.posture_check import PostureCheck

    if not applies(peer):
        return []
    checks = db.query(PostureCheck).filter(PostureCheck.org_id == peer.org_id,
                                           PostureCheck.processes.isnot(None)).all()
    if not checks:
        return []
    platform = (_report(peer) or {}).get("os") or peer.os
    return _requirements.processes_for(checks, platform if platform in PLATFORMS else None)


def tunnel_networks(db) -> list:
    """The VPN's own subnets (default overlay and extra overlays): an address in them is the
    tunnel, not where the device is. The default 100.169.0.0/16 is not CGNAT space."""
    import ipaddress

    from app.models.overlay import Overlay
    from app.models.server_config import ServerConfig

    texts = []
    cfg = db.query(ServerConfig).first()
    if cfg is not None and cfg.address:
        texts += cfg.address.split(",")
    texts += [o.subnet for o in db.query(Overlay).all()]
    out = []
    for text in texts:
        try:
            out.append(ipaddress.ip_network(text.strip(), strict=False))
        except ValueError:
            continue
    return out


def _source_checks(db, location_only: bool = False) -> dict[int, list[int]]:
    """``{org id: [check ids]}`` of the checks that depend on the public source IP (or only on its
    country)."""
    from app.models.posture_check import PostureCheck
    from app.services import posture_requirements as req

    out: dict[int, list[int]] = {}
    for check in db.query(PostureCheck).filter(
            (PostureCheck.location.isnot(None)) | (PostureCheck.network.isnot(None))).all():
        if (req.location(check) is not None) if location_only else needs_source(check):
            out.setdefault(check.org_id, []).append(check.id)
    return out


def source_matters(db, peer) -> bool:
    """Some check of the device's organization depends on its public source IP."""
    return peer.org_id in _source_checks(db)


_geoip_generation: int | None = None  # the GeoIP database the last track_sources evaluated against


def track_sources(db, statuses=None, now: datetime | None = None) -> list[int]:
    """Called by the alert loop: the GeoIP database (reloaded when its file changes) and the public
    IP of every online device from its WireGuard endpoint. Re-evaluates the devices whose IP changed,
    whose IP went stale while a check still passed on it, or all of them (location checks) when the
    database changed. Does nothing (not even ``wg show``) when no organization has a check that
    depends on the public IP."""
    from app.models.peer import Peer
    from app.services import geoip_service

    global _geoip_generation
    now = now or _utcnow()
    geoip_service.reload_if_changed()
    generation = geoip_service.generation()
    database_changed, _geoip_generation = generation != _geoip_generation, generation
    by_org = _source_checks(db)
    if not by_org:
        return []
    if statuses is None:
        from app.services import wg_service
        statuses = wg_service.get_peer_statuses()
    peers = db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None),
                                  Peer.org_id.in_(list(by_org))).all()
    todo = []
    for peer in peers:
        st = statuses.get(peer.public_key)
        if st is not None and st.is_online and st.endpoint and note_public_ip(peer, st.endpoint, "wireguard", now):
            todo.append(peer)
    db.commit()
    located = _source_checks(db, location_only=True) if database_changed else {}
    fresh = public_ip_fresh()
    for peer in peers:
        if peer in todo:
            continue
        if peer.org_id in located:
            todo.append(peer)
            continue
        at = _naive(peer.public_ip_at)
        if at is not None and now - at > fresh:
            results = check_results(peer)
            if any((results.get(str(cid)) or {}).get("status") == OK for cid in by_org[peer.org_id]):
                todo.append(peer)  # went stale: the checks must stop passing on an old address
    return refresh(db, todo, now) if todo else []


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


def dns_cidrs(peer, cfg) -> set[str]:
    """The DNS servers the device is told to use (its tunnel DNS): kept reachable in quarantine,
    or it could not resolve its update servers, nor the hub to report a fix."""
    import ipaddress

    from app.services.dns_service import dns_for

    out = set()
    for token in (dns_for(peer, cfg) or "").split(","):
        try:
            ip = ipaddress.ip_address(token.strip())
        except ValueError:
            continue  # a search domain
        out.add(f"{ip}/{ip.max_prefixlen}")
    return out


def quarantine_cidrs(db, peer, cfg) -> set[str]:
    """Where a device in quarantine may go: its organization's remediation networks and its DNS."""
    return remediation_cidrs(db, peer.org_id) | dns_cidrs(peer, cfg)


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
