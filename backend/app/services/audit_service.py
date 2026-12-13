import json
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models.audit import AuditLog

# Never written to the log, even as a diff: only "changed" is recorded.
SECRET_FIELDS = {"password", "password_hash", "private_key", "preshared_key", "ad_bind_password", "key_hash"}
REDACTED = "••••"


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return str(value)


def snapshot(obj, fields) -> dict:
    """The current values of `fields` on a model instance, JSON-friendly."""
    return {f: _plain(getattr(obj, f, None)) for f in fields}


def diff(before: dict, after: dict) -> dict:
    """{"field": {"old": x, "new": y}} for every field whose value changed."""
    out = {}
    for field in sorted(set(before) | set(after)):
        old, new = before.get(field), after.get(field)
        if old == new:
            continue
        if field in SECRET_FIELDS:
            old, new = (REDACTED if old else None), REDACTED
        out[field] = {"old": old, "new": new}
    return out


def log(
    db: Session,
    action: str,
    user_id: int | None = None,
    target_type: str | None = None,
    target_id: int | None = None,
    details: dict | None = None,
    ip_address: str | None = None,
    actor_device_id: int | None = None,
    changes: dict | None = None,
) -> None:
    entry = AuditLog(
        action=action,
        user_id=user_id,
        target_type=target_type,
        target_id=target_id,
        details=json.dumps(details) if details else None,
        ip_address=ip_address,
        actor_device_id=actor_device_id,
        changes=json.dumps(changes, default=str) if changes else None,
    )
    db.add(entry)
    db.commit()


def list_logs(
    db: Session,
    limit: int = 100,
    offset: int = 0,
    target_type: str | None = None,
) -> list[AuditLog]:
    query = db.query(AuditLog).order_by(AuditLog.timestamp.desc())
    if target_type:
        query = query.filter(AuditLog.target_type == target_type)
    return query.offset(offset).limit(limit).all()
