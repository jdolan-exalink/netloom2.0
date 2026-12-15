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
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import or_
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
STALE_AFTER = timedelta(days=7)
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

def _json(resp: httpx.Response) -> dict:
    resp.raise_for_status()
    return resp.json()


def fetch_intune(cfg: dict, secret: str, client: httpx.Client, **_) -> list[Device]:
    """Graph `deviceManagement/managedDevices` with an app token (DeviceManagementManagedDevices.Read.All)."""
    token = _json(client.post(
        f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token",
        data={"grant_type": "client_credentials", "client_id": cfg["client_id"], "client_secret": secret,
              "scope": "https://graph.microsoft.com/.default"}))["access_token"]
    url = ("https://graph.microsoft.com/v1.0/deviceManagement/managedDevices"
           "?$select=id,deviceName,serialNumber,complianceState,lastSyncDateTime&$top=999")
    out: list[Device] = []
    while url:
        page = _json(client.get(url, headers={"Authorization": f"Bearer {token}"}))
        for d in page.get("value", []):
            state = d.get("complianceState") or "unknown"
            out.append(Device(str(d.get("id")), _str(d.get("deviceName")), _str(d.get("serialNumber")),
                              state == "compliant", state))
        url = page.get("@odata.nextLink")
    return out


def fetch_crowdstrike(cfg: dict, secret: str, client: httpx.Client, client_id: str | None = None, **_) -> list[Device]:
    """Hosts with a Falcon sensor; compliant while not contained (`Hosts: Read`)."""
    base = cfg["base_url"].rstrip("/")
    token = _json(client.post(f"{base}/oauth2/token",
                              data={"client_id": client_id or cfg["client_id"], "client_secret": secret}))["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    ids: list[str] = []
    offset = 0
    while True:
        page = _json(client.get(f"{base}/devices/queries/devices/v1", params={"limit": 5000, "offset": offset}, headers=h))
        batch = page.get("resources") or []
        ids.extend(batch)
        total = ((page.get("meta") or {}).get("pagination") or {}).get("total", 0)
        offset += len(batch)
        if not batch or offset >= total:
            break
    out: list[Device] = []
    for i in range(0, len(ids), 100):
        page = _json(client.post(f"{base}/devices/entities/devices/v2", json={"ids": ids[i:i + 100]}, headers=h))
        for d in page.get("resources") or []:
            status = d.get("status") or "unknown"
            out.append(Device(str(d.get("device_id")), _str(d.get("hostname")), _str(d.get("serial_number")),
                              status == "normal", status))
    return out


def fetch_sentinelone(cfg: dict, secret: str, client: httpx.Client, **_) -> list[Device]:
    """Agents; compliant while active, clean and not network-quarantined (API token, read)."""
    base = cfg["base_url"].rstrip("/")
    h = {"Authorization": f"ApiToken {secret}"}
    out: list[Device] = []
    cursor = None
    while True:
        params = {"limit": 1000, **({"cursor": cursor} if cursor else {})}
        page = _json(client.get(f"{base}/web/api/v2.1/agents", params=params, headers=h))
        for d in page.get("data") or []:
            problems = []
            if not d.get("isActive"):
                problems.append("inactive")
            if d.get("infected"):
                problems.append("infected")
            if d.get("networkStatus") == "disconnected":
                problems.append("isolated")
            out.append(Device(str(d.get("id")), _str(d.get("computerName")), _str(d.get("serialNumber")),
                              not problems, ", ".join(problems) or "healthy"))
        cursor = (page.get("pagination") or {}).get("nextCursor")
        if not cursor:
            return out


FETCHERS = {"intune": fetch_intune, "crowdstrike": fetch_crowdstrike, "sentinelone": fetch_sentinelone}


# --- storing -----------------------------------------------------------------------------------

def _record(integration_id: int, d: Device, now: datetime) -> DeviceComplianceRecord:
    return DeviceComplianceRecord(
        integration_id=integration_id, external_id=d.external_id[:255], hostname=d.hostname,
        host_norm=norm_host(d.hostname), serial=d.serial, serial_norm=norm_serial(d.serial),
        compliant=bool(d.compliant), detail=_str(d.detail, 200), seen_at=now)


def _default_fetch(integ: DeviceIntegration) -> list[Device]:
    secret = secret_box.decrypt(integ.secret, secret_box.MDM) if integ.secret else ""
    with httpx.Client(timeout=TIMEOUT) as client:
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


def _verdict_map(db: Session) -> dict:
    """What the posture requirement sees, to tell whether a sync changed anything."""
    rows = (db.query(DeviceComplianceRecord.integration_id, DeviceComplianceRecord.host_norm,
                     DeviceComplianceRecord.serial_norm, DeviceComplianceRecord.compliant).all())
    return {tuple(r[:3]): r[3] for r in rows}


def sync(db: Session, integ: DeviceIntegration, fetch=None, now: datetime | None = None) -> bool:
    """Replace the integration's snapshot. A failure keeps the previous one and records the error.
    Re-evaluates posture when the requirement is on. Returns True on success."""
    now = now or _utcnow()
    integ.last_attempt_at = now
    try:
        devices = (fetch or _default_fetch)(integ)
    except Exception as exc:  # noqa: BLE001  any provider/network error: keep the old snapshot
        integ.last_error = _error_text(integ, exc)
        db.commit()
        logger.warning("MDM/EDR sync of %s failed: %s", integ.name, integ.last_error)
        return False
    before = _verdict_map(db)
    db.query(DeviceComplianceRecord).filter(DeviceComplianceRecord.integration_id == integ.id).delete()
    seen: set[str] = set()
    for d in devices:
        if not d.external_id or d.external_id in seen:
            continue
        seen.add(d.external_id)
        db.add(_record(integ.id, d, now))
    integ.last_sync_at, integ.last_error, integ.device_count = now, None, len(seen)
    db.commit()
    if _verdict_map(db) != before:
        _reevaluate(db, now)
    return True


def _reevaluate(db: Session, now: datetime) -> None:
    from app.models.server_config import ServerConfig
    from app.services import posture_service
    cfg = db.query(ServerConfig).first()
    if cfg is not None and cfg.posture_managed:
        posture_service.refresh(db, now=now)


def run_if_due(db: Session, now: datetime | None = None, fetch=None) -> None:
    """Every enabled pull integration whose last attempt is 15 minutes old (HA leader tick)."""
    now = now or _utcnow()
    for integ in db.query(DeviceIntegration).filter(DeviceIntegration.enabled.is_(True),
                                                    DeviceIntegration.provider.in_(PULL)).all():
        if integ.last_attempt_at is None or now - integ.last_attempt_at >= SYNC_EVERY:
            sync(db, integ, fetch=fetch, now=now)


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
    before = _verdict_map(db)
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
            for col in ("hostname", "host_norm", "serial", "serial_norm", "compliant", "detail", "seen_at"):
                setattr(row, col, getattr(new, col))
    integ.last_sync_at, integ.last_error = now, None
    db.flush()
    integ.device_count = db.query(DeviceComplianceRecord).filter(DeviceComplianceRecord.integration_id == integ.id).count()
    db.commit()
    if _verdict_map(db) != before:
        _reevaluate(db, now)
    return len(devices)


# --- lookups -----------------------------------------------------------------------------------

def verdicts(db: Session, report: dict | None, now: datetime | None = None) -> list[dict]:
    """What each enabled integration says about the device in ``report`` (serial first)."""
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
    rows = (db.query(DeviceComplianceRecord, DeviceIntegration)
            .join(DeviceIntegration, DeviceIntegration.id == DeviceComplianceRecord.integration_id)
            .filter(DeviceIntegration.enabled.is_(True), DeviceComplianceRecord.seen_at >= now - STALE_AFTER,
                    or_(*keys))
            .all())
    best: dict[int, tuple] = {}
    for rec, integ in rows:
        by_serial = bool(serial) and rec.serial_norm == serial
        rank = (by_serial, rec.seen_at)
        if integ.id not in best or rank > best[integ.id][0]:
            best[integ.id] = (rank, rec, integ)
    out = []
    for iid in sorted(best):
        (by_serial, _), rec, integ = best[iid]
        out.append({"integration": integ.name, "provider": integ.provider, "compliant": rec.compliant,
                    "detail": rec.detail, "matched_by": "serial" if by_serial else "hostname",
                    "seen_at": rec.seen_at.isoformat() + "Z"})
    return out


def has_identity(report: dict | None) -> bool:
    return bool(report) and bool(norm_serial(report.get("serial_number")) or norm_host(report.get("hostname")))


def any_enabled(db: Session) -> bool:
    """Cached per session (the peer list asks once per row)."""
    key = "mdm_any_enabled"
    if key not in db.info:
        db.info[key] = db.query(DeviceIntegration.id).filter(DeviceIntegration.enabled.is_(True)).first() is not None
    return db.info[key]
