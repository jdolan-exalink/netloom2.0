"""Event export to SIEMs (docs/SIEM.md).

Audit entries (and, per destination, connection events) become version-1 events and are queued in
`event_export_outbox`, in the transaction that wrote them, one row per destination whose filters
accept them. The leader drains the queue in batches with retries (`run_once`).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.event_export import EventExportDestination, EventExportOutbox
from app.services import event_export_transport as transport
from app.utils import secret_box

logger = logging.getLogger(__name__)

EVENT_VERSION = 1
WEBHOOK, SYSLOG = "webhook", "syslog"
PENDING, DELIVERED, FAILED = "pending", "delivered", "failed"

INTERVAL = 5  # seconds between worker passes
BATCH_SIZE = 100
MAX_ATTEMPTS = 12  # 30 s, 1, 2, 4, 8, 16, 32 min, then hourly: ~6 h in all
BASE_BACKOFF = 30
MAX_BACKOFF = 3600
MAX_QUEUE = 100_000  # pending rows per destination; older ones are dropped and counted
KEEP_DONE = timedelta(days=7)
ERROR_LIMIT = 300

# Never exported even if a caller put them in details (defence in depth: audit details are clean).
_SECRET_KEYS = {"password", "password_hash", "private_key", "preshared_key", "ad_bind_password", "key_hash",
                "secret", "client_secret", "token", "access_token", "refresh_token", "header_value",
                "hmac_secret", "api_key"}
_REDACTED = "••••"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _scrub(value):
    if isinstance(value, dict):
        return {k: (_REDACTED if str(k).lower() in _SECRET_KEYS and v not in (None, "", "changed") else _scrub(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _loads(text: str | None):
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return {"raw": text}


def _org_name(db: Session, org_id: int | None) -> str | None:
    from app.models.organization import Organization

    org = db.get(Organization, org_id) if org_id is not None else None
    return org.name if org is not None else None


def _target_name(db: Session, target_type: str | None, target_id: int | None) -> str | None:
    import importlib

    from app.services.audit_service import _TARGETS

    if target_type not in _TARGETS or target_id is None:
        return None
    module, name = _TARGETS[target_type]
    obj = db.get(getattr(importlib.import_module(module), name), target_id)
    if obj is None:
        return None
    for attr in ("name", "username", "device_name"):
        value = getattr(obj, attr, None)
        if isinstance(value, str):
            return value
    return None


# --- events --------------------------------------------------------------------------------

def audit_event(db: Session, entry) -> dict:
    from app.models.user import User

    user = db.get(User, entry.user_id) if entry.user_id is not None else None
    return {
        "version": EVENT_VERSION,
        "id": f"audit:{entry.id}",
        "type": "audit",
        "timestamp": iso(_utcnow()),
        "org_id": entry.org_id,
        "org_name": _org_name(db, entry.org_id),
        "actor": {"user_id": entry.user_id, "username": user.username if user is not None else None,
                  "ip": entry.ip_address, "device_id": entry.actor_device_id},
        "action": entry.action,
        "target": {"type": entry.target_type, "id": entry.target_id,
                   "name": _target_name(db, entry.target_type, entry.target_id)},
        "details": _scrub(_loads(entry.details)),
        "changes": _scrub(_loads(entry.changes)),
        "severity": "info",
    }


def connection_event(db: Session, entry) -> dict:
    details = _loads(entry.details) or {}
    if not isinstance(details, dict):
        details = {"data": details}
    details = {"message": entry.message, **details}
    if entry.peer_ip:
        details.setdefault("peer_ip", entry.peer_ip)
    if entry.duration_ms is not None:
        details.setdefault("duration_ms", entry.duration_ms)
    return {
        "version": EVENT_VERSION,
        "id": f"connection:{entry.id}",
        "type": "connection",
        "timestamp": iso(_utcnow()),
        "org_id": entry.org_id,
        "org_name": _org_name(db, entry.org_id),
        "actor": {"user_id": None, "username": None, "ip": entry.source_ip, "device_id": None},
        "action": f"connection.{entry.event_type}",
        "target": {"type": "peer" if entry.peer_id is not None else None, "id": entry.peer_id,
                   "name": entry.peer_name},
        "details": _scrub(details),
        "changes": None,
        "severity": entry.severity if entry.severity in transport.SYSLOG_SEVERITY else "info",
    }


def sample_event(dest: EventExportDestination, admin) -> dict:
    now = _utcnow()
    return {
        "version": EVENT_VERSION, "id": f"test:{dest.id}:{int(now.timestamp())}", "type": "test",
        "timestamp": iso(now), "org_id": None, "org_name": None,
        "actor": {"user_id": admin.id, "username": admin.username, "ip": None, "device_id": None},
        "action": "siem.test", "target": {"type": "event_export_destination", "id": dest.id, "name": dest.name},
        "details": {"message": "Evento de prueba de NetLoom / NetLoom test event"}, "changes": None,
        "severity": "info",
    }


def _list(text: str | None) -> list | None:
    value = _loads(text)
    return value if isinstance(value, list) and value else None


def accepts(dest: EventExportDestination, event: dict) -> bool:
    if event["type"] == "connection" and not dest.connection_events:
        return False
    orgs = _list(dest.org_ids)
    if orgs is not None and event.get("org_id") not in orgs:
        return False
    prefixes = _list(dest.action_prefixes)
    if prefixes is not None and not any(event["action"].startswith(p) for p in prefixes):
        return False
    return True


# --- queueing ------------------------------------------------------------------------------

def _enqueue(db: Session, entry, build, connection: bool) -> None:
    """Queue `entry` for every enabled destination that wants it. Never raises."""
    try:
        query = db.query(EventExportDestination).filter(EventExportDestination.enabled.is_(True))
        if connection:
            query = query.filter(EventExportDestination.connection_events.is_(True))
        dests = query.all()
    except Exception:  # noqa: BLE001
        logger.exception("Event export: could not read the destinations")
        return
    if not dests:
        return
    # The entry's id. Outside the try: a failing flush is the caller's own error (its commit
    # would raise it anyway), so it propagates unchanged.
    db.flush()
    try:
        event = build(db, entry)
        wanted = [d for d in dests if accepts(d, event)]
        if not wanted:
            return
        text = json.dumps(event, separators=(",", ":"), default=str)
        now = _utcnow()
        for d in wanted:
            db.add(EventExportOutbox(destination_id=d.id, event=text, status=PENDING, attempts=0,
                                     next_attempt_at=now, created_at=now))
    except Exception:  # noqa: BLE001 - exporting must never break the request that produced the event
        logger.exception("Event export: could not queue %s", getattr(entry, "action", None) or getattr(entry, "event_type", None))


def enqueue_audit(db: Session, entry) -> None:
    _enqueue(db, entry, audit_event, connection=False)


def enqueue_connection(db: Session, entry) -> None:
    _enqueue(db, entry, connection_event, connection=True)


# --- delivery ------------------------------------------------------------------------------

def config_of(dest: EventExportDestination) -> dict:
    return json.loads(dest.config or "{}")


def send(dest: EventExportDestination, events: list[dict]) -> None:
    """Deliver `events` to `dest` now. Raises transport.DeliveryError."""
    cfg = config_of(dest)
    if dest.kind == WEBHOOK:
        try:
            header_value = secret_box.decrypt(dest.header_value, secret_box.SIEM) if dest.header_value else None
            hmac_secret = secret_box.decrypt(dest.hmac_secret, secret_box.SIEM) if dest.hmac_secret else None
        except secret_box.SecretUnavailable as exc:
            raise transport.DeliveryError(str(exc)) from exc
        transport.send_webhook(cfg, header_value, hmac_secret, events)
    elif dest.kind == SYSLOG:
        transport.send_syslog(cfg, events)
    else:
        raise transport.DeliveryError(f"Tipo de destino desconocido: {dest.kind}")


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(BASE_BACKOFF * 2 ** max(attempts - 1, 0), MAX_BACKOFF))


def _record(dest: EventExportDestination, error: str | None, now: datetime) -> None:
    if error is None:
        dest.last_success_at = now
        dest.last_error = None
    else:
        dest.last_error = error[:ERROR_LIMIT]
        dest.last_error_at = now


def _error_text(exc: Exception) -> str:
    if isinstance(exc, transport.DeliveryError):
        return str(exc)
    return f"Error inesperado ({type(exc).__name__})"


def prune(db: Session, now: datetime) -> None:
    cutoff = now - KEEP_DONE
    db.query(EventExportOutbox).filter(EventExportOutbox.status == DELIVERED,
                                       EventExportOutbox.delivered_at < cutoff).delete(synchronize_session=False)
    db.query(EventExportOutbox).filter(EventExportOutbox.status == FAILED,
                                       EventExportOutbox.created_at < cutoff).delete(synchronize_session=False)


def enforce_cap(db: Session) -> None:
    """Keep at most MAX_QUEUE pending rows per destination: drop the oldest and count them."""
    counts = (db.query(EventExportOutbox.destination_id, func.count(EventExportOutbox.id))
              .filter(EventExportOutbox.status == PENDING)
              .group_by(EventExportOutbox.destination_id).all())
    for dest_id, count in counts:
        if count <= MAX_QUEUE:
            continue
        # The newest MAX_QUEUE ids stay; everything at or below the next one goes.
        threshold = (db.query(EventExportOutbox.id)
                     .filter(EventExportOutbox.destination_id == dest_id, EventExportOutbox.status == PENDING)
                     .order_by(EventExportOutbox.id.desc()).offset(MAX_QUEUE).limit(1).scalar())
        if threshold is None:
            continue
        dropped = (db.query(EventExportOutbox)
                   .filter(EventExportOutbox.destination_id == dest_id, EventExportOutbox.status == PENDING,
                           EventExportOutbox.id <= threshold)
                   .delete(synchronize_session=False))
        dest = db.get(EventExportDestination, dest_id)
        if dest is not None and dropped:
            dest.dropped_count = (dest.dropped_count or 0) + dropped
            logger.warning("Event export: queue for destination %s full, dropped %d events", dest_id, dropped)


def deliver_destination(db: Session, dest: EventExportDestination, now: datetime) -> int:
    """Send one batch of due rows; returns how many were delivered."""
    rows = (db.query(EventExportOutbox)
            .filter(EventExportOutbox.destination_id == dest.id, EventExportOutbox.status == PENDING,
                    EventExportOutbox.next_attempt_at <= now)
            .order_by(EventExportOutbox.id).limit(BATCH_SIZE).all())
    if not rows:
        return 0
    events, good = [], []
    for row in rows:
        try:
            events.append(json.loads(row.event))
            good.append(row)
        except ValueError:
            row.status, row.last_error = FAILED, "Evento ilegible"
    error = None
    ids = [row.id for row in good]
    if events:
        db.commit()  # don't hold a transaction open while waiting on the network
        try:
            send(dest, events)
        except Exception as exc:  # noqa: BLE001
            error = _error_text(exc)
    done = now
    if events:  # the commit above expired them: reload in one query
        good = db.query(EventExportOutbox).filter(EventExportOutbox.id.in_(ids)).all()
    for row in good:
        if error is None:
            row.status, row.delivered_at, row.last_error = DELIVERED, done, None
        else:
            row.attempts += 1
            row.last_error = error[:ERROR_LIMIT]
            if row.attempts >= MAX_ATTEMPTS:
                row.status = FAILED
            else:
                row.next_attempt_at = done + backoff(row.attempts)
    if events:
        _record(dest, error, done)
    db.commit()
    return len(good) if error is None else 0


def run_once(db: Session, now: datetime | None = None) -> None:
    """One pass of the leader's worker: prune, cap, then a batch per enabled destination."""
    now = now or _utcnow()
    prune(db, now)
    enforce_cap(db)
    db.commit()
    for dest in db.query(EventExportDestination).filter(EventExportDestination.enabled.is_(True)) \
            .order_by(EventExportDestination.id).all():
        try:
            deliver_destination(db, dest, now)
        except Exception:  # noqa: BLE001 - one broken destination never stops the others
            db.rollback()
            logger.exception("Event export: delivery to destination %s failed", dest.id)


def send_test(db: Session, dest: EventExportDestination, admin) -> str | None:
    """Send a test event right now (not through the queue). Returns the error, or None."""
    error = None
    try:
        send(dest, [sample_event(dest, admin)])
    except Exception as exc:  # noqa: BLE001
        error = _error_text(exc)
    _record(dest, error, _utcnow())
    db.commit()
    return error


def status(db: Session, dest: EventExportDestination) -> dict:
    counts = dict(db.query(EventExportOutbox.status, func.count(EventExportOutbox.id))
                  .filter(EventExportOutbox.destination_id == dest.id)
                  .group_by(EventExportOutbox.status).all())
    return {"last_success_at": dest.last_success_at, "last_error": dest.last_error,
            "last_error_at": dest.last_error_at, "queued": counts.get(PENDING, 0),
            "failed": counts.get(FAILED, 0), "dropped": dest.dropped_count or 0}
