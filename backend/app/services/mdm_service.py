"""MDM/EDR integrations (docs/MDM-EDR.md).

Pull integrations (Intune, CrowdStrike, SentinelOne) keep a snapshot of their devices, replaced
on every successful sync; webhooks push theirs. A device's posture report carries its hostname
and serial number, which are looked up here: serial first, then hostname.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets as _secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.device_integration import DeviceComplianceRecord, DeviceIntegration
from app.utils import secret_box

logger = logging.getLogger(__name__)

PULL = ("intune", "crowdstrike", "sentinelone")
WEBHOOK = "webhook"
PROVIDERS = PULL + (WEBHOOK,)
LABELS = {"intune": "Microsoft Intune", "crowdstrike": "CrowdStrike Falcon", "sentinelone": "SentinelOne",
          WEBHOOK: "Webhook"}
SYNC_EVERY = timedelta(minutes=15)
# How long a verdict is trusted without news: a pulled snapshot (an EDR's cached "normal") less
# than a pushed one (tools that post daily). Failing integrations raise an alert after an hour.
PULL_STALE_AFTER = timedelta(days=3)
WEBHOOK_STALE_AFTER = timedelta(days=7)
FAILING_ALERT_AFTER = timedelta(hours=1)
RECHECK_EVERY = timedelta(hours=1)  # full posture re-evaluation: verdicts going stale
MAX_PUSH = 1000
TIMEOUT = 30.0

# Serial numbers that firmware leaves as placeholders: they would match unrelated computers.
_PLACEHOLDER_SERIALS = {
    "", "0", "00000000", "NONE", "N/A", "NA", "NULL", "DEFAULT STRING", "TO BE FILLED BY O.E.M.",
    "SYSTEM SERIAL NUMBER", "CHASSIS SERIAL NUMBER", "NOT SPECIFIED", "NOT APPLICABLE", "INVALID",
    "123456789", "0123456789", "SERIAL", "UNKNOWN",
}


@dataclass
class Device:
    external_id: str
    hostname: str | None
    serial: str | None
    compliant: bool
    detail: str | None
    last_seen: datetime | None = None  # when the tool last heard from the device


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def norm_serial(value) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().upper()
    return None if v in _PLACEHOLDER_SERIALS else v


def norm_host(value) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower().split(".")[0]
    return v or None


def _str(value, limit: int = 255) -> str | None:
    return str(value)[:limit] if value not in (None, "") else None


# --- providers -------------------------------------------------------------------------------

_sleep = time.sleep


def _json(resp: httpx.Response) -> dict:
    resp.raise_for_status()
    return resp.json()


def _call(client: httpx.Client, method: str, url: str, **kw) -> dict:
    """One API call; throttling (429) is retried up to 3 times after its Retry-After (≤ 30 s)."""
    for attempt in range(4):
        resp = client.request(method, url, **kw)
        if resp.status_code != 429 or attempt == 3:
            return _json(resp)
        try:
            wait = float(resp.headers.get("Retry-After", "5"))
        except ValueError:
            wait = 5.0
        _sleep(min(max(wait, 1.0), 30.0))
    raise AssertionError("unreachable")


def _when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def fetch_intune(cfg: dict, secret: str, client: httpx.Client, **_) -> list[Device]:
    """Graph `deviceManagement/managedDevices` with an app token (DeviceManagementManagedDevices.Read.All).
    Compliant also while `inGracePeriod`, as Conditional Access treats it."""
    token = _call(client, "POST", f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token",
                  data={"grant_type": "client_credentials", "client_id": cfg["client_id"], "client_secret": secret,
                        "scope": "https://graph.microsoft.com/.default"})["access_token"]
    url = ("https://graph.microsoft.com/v1.0/deviceManagement/managedDevices"
           "?$select=id,deviceName,serialNumber,complianceState,lastSyncDateTime&$top=999")
    out: list[Device] = []
    while url:
        page = _call(client, "GET", url, headers={"Authorization": f"Bearer {token}"})
        for d in page.get("value", []):
            state = d.get("complianceState") or "unknown"
            out.append(Device(str(d.get("id")), _str(d.get("deviceName")), _str(d.get("serialNumber")),
                              state in ("compliant", "inGracePeriod"), state, _when(d.get("lastSyncDateTime"))))
        url = page.get("@odata.nextLink")
    return out


def fetch_crowdstrike(cfg: dict, secret: str, client: httpx.Client, **_) -> list[Device]:
    """Hosts with a Falcon sensor; compliant while not contained (`Hosts: Read`). The scroll query
    has no 10,000-host ceiling."""
    base = cfg["base_url"].rstrip("/")
    token = _call(client, "POST", f"{base}/oauth2/token",
                  data={"client_id": cfg["client_id"], "client_secret": secret})["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    ids: list[str] = []
    after: str | None = None
    while True:
        params = {"limit": 5000, **({"offset": after} if after else {})}
        page = _call(client, "GET", f"{base}/devices/queries/devices-scroll/v1", params=params, headers=h)
        batch = page.get("resources") or []
        ids.extend(batch)
        pagination = (page.get("meta") or {}).get("pagination") or {}
        after = pagination.get("offset")
        if not batch or not after or len(ids) >= pagination.get("total", 0):
            break
    out: list[Device] = []
    for i in range(0, len(ids), 500):
        page = _call(client, "POST", f"{base}/devices/entities/devices/v2", json={"ids": ids[i:i + 500]}, headers=h)
        for d in page.get("resources") or []:
            status = d.get("status") or "unknown"
            out.append(Device(str(d.get("device_id")), _str(d.get("hostname")), _str(d.get("serial_number")),
                              status == "normal", status, _when(d.get("last_seen"))))
    return out


def fetch_sentinelone(cfg: dict, secret: str, client: httpx.Client, **_) -> list[Device]:
    """Agents; compliant while active, clean and not network-quarantined (API token, read)."""
    base = cfg["base_url"].rstrip("/")
    h = {"Authorization": f"ApiToken {secret}"}
    out: list[Device] = []
    cursor = None
    while True:
        params = {"limit": 1000, "isDecommissioned": "false", **({"cursor": cursor} if cursor else {})}
        page = _call(client, "GET", f"{base}/web/api/v2.1/agents", params=params, headers=h)
        for d in page.get("data") or []:
            problems = []
            if not d.get("isActive"):
                problems.append("inactive")
            if d.get("infected"):
                problems.append("infected")
            if d.get("networkStatus") == "disconnected":
                problems.append("isolated")
            out.append(Device(str(d.get("id")), _str(d.get("computerName")), _str(d.get("serialNumber")),
                              not problems, ", ".join(problems) or "healthy", _when(d.get("lastActiveDate"))))
        cursor = (page.get("pagination") or {}).get("nextCursor")
        if not cursor:
            return out


FETCHERS = {"intune": fetch_intune, "crowdstrike": fetch_crowdstrike, "sentinelone": fetch_sentinelone}


# --- storing -----------------------------------------------------------------------------------

def _record(integration_id: int, d: Device, now: datetime) -> DeviceComplianceRecord:
    return DeviceComplianceRecord(
        integration_id=integration_id, external_id=d.external_id[:255], hostname=d.hostname,
        host_norm=norm_host(d.hostname), serial=d.serial, serial_norm=norm_serial(d.serial),
        compliant=bool(d.compliant), detail=_str(d.detail, 200), seen_at=now, last_seen=d.last_seen)


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT)  # no redirects (httpx default): the secret stays on the configured host


def _default_fetch(integ: DeviceIntegration) -> list[Device]:
    secret = secret_box.decrypt(integ.secret, secret_box.MDM) if integ.secret else ""
    with _http_client() as client:
        return FETCHERS[integ.provider](json.loads(integ.config or "{}"), secret, client)


def _error_text(integ: DeviceIntegration, exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    try:
        secret = secret_box.decrypt(integ.secret, secret_box.MDM) if integ.secret else ""
    except Exception:  # noqa: BLE001
        secret = ""
    if secret:
        text = text.replace(secret, "***")
    return text[:300]


def sync(db: Session, integ: DeviceIntegration, fetch=None, now: datetime | None = None) -> bool:
    """Replace the integration's snapshot. A failure keeps the previous one and records the error.
    Re-evaluates posture when the requirement is on (also with an identical snapshot: it may lift
    failures from a stale period). Returns True on success."""
    now = now or _utcnow()
    integ.last_attempt_at = now
    try:
        devices = (fetch or _default_fetch)(integ)
    except Exception as exc:  # noqa: BLE001  any provider/network error: keep the old snapshot
        integ.last_error = _error_text(integ, exc)
        db.commit()
        logger.warning("MDM/EDR sync of %s failed: %s", integ.name, integ.last_error)
        return False
    db.query(DeviceComplianceRecord).filter(DeviceComplianceRecord.integration_id == integ.id).delete()
    seen: set[str] = set()
    for d in devices:
        if not d.external_id or d.external_id in seen:
            continue
        seen.add(d.external_id)
        db.add(_record(integ.id, d, now))
    integ.last_sync_at, integ.last_error, integ.device_count = now, None, len(seen)
    db.commit()
    _reevaluate(db, now)
    return True


_last_recheck: datetime | None = None


def _reevaluate(db: Session, now: datetime) -> None:
    global _last_recheck
    from app.models.server_config import ServerConfig
    from app.services import posture_service
    from app.models.posture_check import PostureCheck
    cfg = db.query(ServerConfig).first()
    if cfg is not None and (cfg.posture_managed
                            or db.query(PostureCheck.id).filter(PostureCheck.managed.is_(True)).first()):
        posture_service.refresh(db, now=now)
        _last_recheck = now


def run_if_due(db: Session, now: datetime | None = None, fetch=None) -> None:
    """Every enabled pull integration whose last attempt is 15 minutes old (HA leader tick)."""
    now = now or _utcnow()
    for integ in db.query(DeviceIntegration).filter(DeviceIntegration.enabled.is_(True),
                                                    DeviceIntegration.provider.in_(PULL)).all():
        if integ.last_attempt_at is None or now - integ.last_attempt_at >= SYNC_EVERY:
            try:
                sync(db, integ, fetch=fetch, now=now)
            except Exception:  # noqa: BLE001  a DB error: the next integration gets a clean session
                db.rollback()
                logger.exception("MDM/EDR sync of %s failed", integ.name)
    # Verdicts going stale change results with no new report or sync: re-check hourly.
    if _last_recheck is None or now - _last_recheck >= RECHECK_EVERY or now < _last_recheck:
        _reevaluate(db, now)


def failing(db: Session, now: datetime | None = None) -> list[DeviceIntegration]:
    """Enabled pull integrations that keep failing (for alerts)."""
    now = now or _utcnow()
    out = []
    for integ in db.query(DeviceIntegration).filter(DeviceIntegration.enabled.is_(True),
                                                    DeviceIntegration.provider.in_(PULL),
                                                    DeviceIntegration.last_error.isnot(None)).all():
        if integ.last_sync_at is None or now - integ.last_sync_at >= FAILING_ALERT_AFTER:
            out.append(integ)
    return out


def requirement_active(db: Session) -> bool:
    """With no enabled integration, "managed" is not applied (pausing the last one must not
    quarantine every device)."""
    return db.query(DeviceIntegration.id).filter(DeviceIntegration.enabled.is_(True)).first() is not None


# --- webhooks ----------------------------------------------------------------------------------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def rotate_token(db: Session, integ: DeviceIntegration) -> str:
    token = "nlc_" + _secrets.token_urlsafe(32)
    integ.token_hash = _hash(token)
    db.commit()
    return token


def create_webhook(db: Session, name: str) -> tuple[DeviceIntegration, str]:
    integ = DeviceIntegration(provider=WEBHOOK, name=name, enabled=True, config="{}")
    db.add(integ)
    db.flush()
    return integ, rotate_token(db, integ)


def webhook_for(db: Session, token: str | None) -> DeviceIntegration | None:
    if not token:
        return None
    integ = db.query(DeviceIntegration).filter(DeviceIntegration.token_hash == _hash(token),
                                               DeviceIntegration.provider == WEBHOOK).first()
    return integ if integ is not None and integ.enabled else None


def ingest(db: Session, integ: DeviceIntegration, devices: list[Device], now: datetime | None = None) -> int:
    """Upsert pushed devices (by their id in the tool)."""
    now = now or _utcnow()
    existing = {r.external_id: r for r in db.query(DeviceComplianceRecord)
                .filter(DeviceComplianceRecord.integration_id == integ.id,
                        DeviceComplianceRecord.external_id.in_([d.external_id for d in devices])).all()}
    for d in devices:
        new = _record(integ.id, d, now)
        row = existing.get(d.external_id)
        if row is None:
            db.add(new)
            existing[d.external_id] = new
        else:
            for col in ("hostname", "host_norm", "serial", "serial_norm", "compliant", "detail", "seen_at", "last_seen"):
                setattr(row, col, getattr(new, col))
    integ.last_sync_at, integ.last_error = now, None
    db.flush()
    integ.device_count = db.query(DeviceComplianceRecord).filter(DeviceComplianceRecord.integration_id == integ.id).count()
    db.commit()
    _reevaluate(db, now)
    return len(devices)


# --- lookups -----------------------------------------------------------------------------------

def verdicts(db: Session, report: dict | None, now: datetime | None = None) -> list[dict]:
    """What each enabled integration says about the device in ``report``.

    A serial known to any integration decides alone; the name is used only when no integration
    knows the serial, and never matches a record carrying a different serial. Among duplicates
    (re-enrolled devices) the one the tool heard from last wins.
    """
    if not report:
        return []
    serial, host = norm_serial(report.get("serial_number")), norm_host(report.get("hostname"))
    if not serial and not host:
        return []
    now = now or _utcnow()
    keys = []
    if serial:
        keys.append(DeviceComplianceRecord.serial_norm == serial)
    if host:
        keys.append(DeviceComplianceRecord.host_norm == host)
    fresh = or_(
        and_(DeviceIntegration.provider == WEBHOOK, DeviceComplianceRecord.seen_at >= now - WEBHOOK_STALE_AFTER),
        and_(DeviceIntegration.provider != WEBHOOK, DeviceComplianceRecord.seen_at >= now - PULL_STALE_AFTER),
    )
    rows = (db.query(DeviceComplianceRecord, DeviceIntegration)
            .join(DeviceIntegration, DeviceIntegration.id == DeviceComplianceRecord.integration_id)
            .filter(DeviceIntegration.enabled.is_(True), fresh, or_(*keys))
            .all())
    by_serial = [(r, i) for r, i in rows if serial and r.serial_norm == serial]
    if by_serial:
        rows, matched_by = by_serial, "serial"
    else:
        rows = [(r, i) for r, i in rows if host and r.host_norm == host and not (serial and r.serial_norm)]
        matched_by = "hostname"
    best: dict[int, tuple] = {}
    for rec, integ in rows:
        rank = (rec.last_seen or datetime.min, rec.seen_at, rec.id)
        if integ.id not in best or rank > best[integ.id][0]:
            best[integ.id] = (rank, rec, integ)
    return [{"integration": integ.name, "integration_id": integ.id, "provider": integ.provider,
             "compliant": rec.compliant, "detail": rec.detail, "matched_by": matched_by,
             "seen_at": rec.seen_at.isoformat() + "Z"}
            for _, (_, rec, integ) in sorted(best.items())]


def has_identity(report: dict | None) -> bool:
    return bool(report) and bool(norm_serial(report.get("serial_number")) or norm_host(report.get("hostname")))


def any_enabled(db: Session) -> bool:
    """Cached per session (the peer list asks once per row)."""
    key = "mdm_any_enabled"
    if key not in db.info:
        db.info[key] = db.query(DeviceIntegration.id).filter(DeviceIntegration.enabled.is_(True)).first() is not None
    return db.info[key]
