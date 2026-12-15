"""Enrollment keys: create, list, revoke, and consume (machine joins the VPN)."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.enrollment_key import EnrollmentKey
from app.models.group import PeerGroup
from app.models.peer import Peer
from app.models.user import User
from app.models.user_group import UserGroup
from app.services.auth_service import NO_LOCAL_PASSWORD
from app.services.membership import grant_default_all_group

KEY_PREFIX = "nlek_"
MACHINE = "machine"


class EnrollmentError(Exception):
    """The key cannot be used. The message is safe to show to the machine."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def status_of(key: EnrollmentKey, now: datetime | None = None) -> str:
    now = now or _now()
    if key.revoked_at:
        return "revoked"
    if key.expires_at and key.expires_at <= now:
        return "expired"
    if key.max_uses is not None and key.uses >= key.max_uses:
        return "exhausted"
    return "active"


def to_dict(key: EnrollmentKey, db: Session | None = None) -> dict:
    overlay_name = None
    if db is not None and key.overlay_id is not None:
        from app.models.overlay import Overlay

        overlay = db.get(Overlay, key.overlay_id)
        overlay_name = overlay.name if overlay else None
    return {
        "id": key.id, "name": key.name, "key_prefix": key.key_prefix, "reusable": key.reusable,
        "max_uses": key.max_uses, "uses": key.uses, "group_ids": json.loads(key.group_ids or "[]"),
        "tunnel_mode": key.tunnel_mode, "device_type": key.device_type, "expires_at": key.expires_at,
        "revoked_at": key.revoked_at, "last_used_at": key.last_used_at, "created_at": key.created_at,
        "status": status_of(key),
        "org_id": key.org_id,
        "overlay_id": key.overlay_id, "overlay_name": overlay_name,
        "preapproved": key.preapproved,
    }


def usable_overlay(db: Session, overlay_id: int | None, org_id: int):
    """The overlay a key of `org_id` may enroll into: same organization and enabled.

    None means the default network (wg0), shared by every organization. Raises ValueError.
    """
    if overlay_id is None:
        return None
    from app.models.overlay import Overlay

    overlay = db.get(Overlay, overlay_id)
    if overlay is None or overlay.org_id != org_id:
        raise ValueError("Red VPN no encontrada")
    if not overlay.enabled:
        raise ValueError(f"La red VPN {overlay.name} está deshabilitada")
    return overlay


def create_key(db: Session, data, created_by: int | None, org_id: int | None = None) -> tuple[EnrollmentKey, str]:
    """The key enrolls machines into `org_id`; its groups must be of that organization."""
    from app.models.organization import DEFAULT_ORG_ID

    org_id = org_id or DEFAULT_ORG_ID
    if data.group_ids:
        found = {g for (g,) in db.query(PeerGroup.id).filter(PeerGroup.id.in_(data.group_ids),
                                                               PeerGroup.org_id == org_id)}
        missing = sorted(set(data.group_ids) - found)
        if missing:
            raise ValueError(f"Grupos inexistentes: {missing}")
    overlay_id = getattr(data, "overlay_id", None)
    usable_overlay(db, overlay_id, org_id)
    raw = KEY_PREFIX + secrets.token_urlsafe(32)
    key = EnrollmentKey(
        name=data.name,
        key_hash=hash_key(raw),
        key_prefix=raw[: len(KEY_PREFIX) + 6],
        reusable=data.reusable,
        max_uses=data.max_uses,
        group_ids=json.dumps(sorted(set(data.group_ids))),
        tunnel_mode=data.tunnel_mode,
        device_type=data.device_type,
        overlay_id=overlay_id,
        preapproved=getattr(data, "preapproved", True),
        expires_at=_now() + timedelta(hours=data.expires_in_hours) if data.expires_in_hours else None,
        created_by=created_by,
        org_id=org_id,
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    return key, raw


def revoke_key(db: Session, key: EnrollmentKey) -> None:
    if not key.revoked_at:
        key.revoked_at = _now()
        db.commit()


_HOST_RE = re.compile(r"[^a-z0-9-]+")


def _machine_username(db: Session, hostname: str) -> str:
    base = _HOST_RE.sub("-", hostname.lower()).strip("-")[:40] or "machine"
    name = base
    n = 2
    while db.query(User.id).filter(User.username == name).first():
        name = f"{base}-{n}"
        n += 1
    return name


def consume(db: Session, raw: str, hostname: str, os_type: str | None = None) -> tuple[User, Peer]:
    """Spend one use of the key and create the machine identity plus its peer.

    The key row is locked by a conditional UPDATE so two machines racing on a
    single-use key cannot both get in.
    """
    from app.schemas.peer import RoadWarriorCreate
    from app.services.peer_service import create_roadwarrior

    key = db.query(EnrollmentKey).filter(EnrollmentKey.key_hash == hash_key(raw.strip())).first()
    if key is None:
        raise EnrollmentError("Clave de alta inválida")
    state = status_of(key)
    if state != "active":
        raise EnrollmentError({"expired": "La clave de alta venció", "exhausted": "La clave de alta ya se usó",
                               "revoked": "La clave de alta fue revocada"}[state])

    try:  # checked again at use: the network may have been disabled or moved since
        usable_overlay(db, key.overlay_id, key.org_id)
    except ValueError:
        raise EnrollmentError("La red VPN de esta clave no está disponible")

    q = db.query(EnrollmentKey).filter(EnrollmentKey.id == key.id, EnrollmentKey.revoked_at.is_(None))
    if key.max_uses is not None:
        q = q.filter(EnrollmentKey.uses < key.max_uses)
    if q.update({EnrollmentKey.uses: EnrollmentKey.uses + 1, EnrollmentKey.last_used_at: _now()},
                synchronize_session=False) != 1:
        db.rollback()
        raise EnrollmentError("La clave de alta ya se usó")

    username = _machine_username(db, hostname)
    user = User(
        username=username,
        password_hash=NO_LOCAL_PASSWORD,
        is_active=True,
        is_admin=False,
        must_change_password=False,
        onboarding_completed=True,
        auth_source=MACHINE,
        org_id=key.org_id,  # the machine joins the key's organization
    )
    db.add(user)
    db.flush()

    # Only groups still in the key's organization (a group could have been deleted/recreated).
    group_ids = [gid for (gid,) in db.query(PeerGroup.id).filter(
        PeerGroup.id.in_(json.loads(key.group_ids or "[]") or [-1]), PeerGroup.org_id == key.org_id)]
    if group_ids:
        for gid in group_ids:
            db.add(UserGroup(user_id=user.id, group_id=gid))
    else:
        grant_default_all_group(db, user.id, key.org_id)
    db.flush()

    peer = create_roadwarrior(
        db,
        RoadWarriorCreate(name=username, device_type=key.device_type if key.device_type != "router" else "server",
                          tunnel_mode=key.tunnel_mode, persistent_keepalive=25, overlay_id=key.overlay_id),
        created_by=key.created_by or user.id,
        owner_user_id=user.id,
        org_id=key.org_id,
    )
    if os_type:
        peer.os = os_type[:20]
    peer.description = f"Alta con la clave «{key.name}»"
    from app.services import approval_service
    pending = not key.preapproved and approval_service.approval_required(db)
    if pending:
        approval_service.mark_new_pending(db, peer)
    db.commit()
    db.refresh(peer)
    if pending:
        from app.services import wg_service
        wg_service.apply_config(db)  # it was added to WireGuard when it was created
    return user, peer


ENROLL_URI_VERSION = 1


def enroll_uri(server: str, fingerprint: str, raw_key: str, net: str = "") -> str:
    """netloom://enroll?v=1&server=<host:port>&fp=<sha256 hex>&key=<nlek_…>&net=<network name>

    Every value is percent-encoded (RFC 3986 unreserved characters stay as they are); the format
    is documented in docs/CLIENT_API.md ("QR enrollment") because the mobile app parses it.
    """
    from urllib.parse import quote

    parts = [("v", str(ENROLL_URI_VERSION)), ("server", server), ("fp", fingerprint.lower()),
             ("key", raw_key), ("net", net or "")]
    return "netloom://enroll?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in parts)


def certificate_pins(cert_path: str) -> tuple[str | None, str | None]:
    """(SHA-256 of the certificate DER for the agent, curl --pinnedpubkey value). None if unreadable."""
    import base64

    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    try:
        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
    except (OSError, ValueError):
        return None, None
    der = cert.public_bytes(serialization.Encoding.DER)
    spki = cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest(), "sha256//" + base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _revoke_keys_of_deleted_overlay(mapper, connection, target) -> None:  # noqa: ARG001
    """Deleting a VPN network revokes the keys that enrolled into it.

    Otherwise PostgreSQL's ON DELETE SET NULL would quietly turn them into keys for the
    default network (wg0), which is not what the administrator handed out.
    """
    from sqlalchemy import update

    connection.execute(
        update(EnrollmentKey.__table__)
        .where(EnrollmentKey.__table__.c.overlay_id == target.id, EnrollmentKey.__table__.c.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def install_hooks() -> None:
    from sqlalchemy import event

    from app.models.overlay import Overlay

    if not event.contains(Overlay, "before_delete", _revoke_keys_of_deleted_overlay):
        event.listen(Overlay, "before_delete", _revoke_keys_of_deleted_overlay)


install_hooks()
