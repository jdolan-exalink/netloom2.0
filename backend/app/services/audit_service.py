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
    org_id: int | None = None,
) -> None:
    if org_id is None:
        org_id = _org_of(db, target_type, target_id, user_id, actor_device_id)
    entry = AuditLog(
        org_id=org_id,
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
    from app.services import event_export_service

    event_export_service.enqueue_audit(db, entry)  # same transaction; never raises (docs/SIEM.md)
    db.commit()


_TARGETS = {
    "peer": ("app.models.peer", "Peer"),
    "user": ("app.models.user", "User"),
    "device": ("app.models.device", "Device"),
    "policy": ("app.models.group", "Policy"),
    "group": ("app.models.group", "PeerGroup"),
    "network": ("app.models.network", "Network"),
    "ip_group": ("app.models.ip_group", "IpGroup"),
    "enrollment_key": ("app.models.enrollment_key", "EnrollmentKey"),
    "dns_record": ("app.models.dns_record", "DnsRecord"),
    "overlay": ("app.models.overlay", "Overlay"),
    "api_token": ("app.models.api_token", "ApiToken"),
    "posture_check": ("app.models.posture_check", "PostureCheck"),
}


def _org_of(db: Session, target_type, target_id, user_id, actor_device_id) -> int:
    """The organization an entry belongs to: its target's, else the actor's, else Default."""
    import importlib

    from app.models.organization import DEFAULT_ORG_ID

    candidates = []
    if target_type in _TARGETS and target_id is not None:
        candidates.append((_TARGETS[target_type], target_id))
    if actor_device_id is not None:
        candidates.append((_TARGETS["device"], actor_device_id))
    if user_id is not None:
        candidates.append((_TARGETS["user"], user_id))
    for (module, name), obj_id in candidates:
        model = getattr(importlib.import_module(module), name)
        obj = db.get(model, obj_id)
        if obj is not None and getattr(obj, "org_id", None):
            return obj.org_id
    return DEFAULT_ORG_ID


def list_logs(
    db: Session,
    limit: int = 100,
    offset: int = 0,
    target_type: str | None = None,
    org_id: int | None = None,
) -> list[AuditLog]:
    query = db.query(AuditLog).order_by(AuditLog.timestamp.desc())
    if org_id is not None:
        query = query.filter(AuditLog.org_id == org_id)
    if target_type:
        query = query.filter(AuditLog.target_type == target_type)
    return query.offset(offset).limit(limit).all()
