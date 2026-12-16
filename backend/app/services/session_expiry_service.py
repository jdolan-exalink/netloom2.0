"""Device session expiry (docs/CLIENT_API.md, "Session expiry").

A person's device loses all access ``server_config.session_expiry_days`` days after the last
interactive sign-in from it (password/AD or SSO through the client API; refreshing tokens does not
count) until the person signs in again. Sites, routers, machines joined with an enrollment key and
devices an admin exempts never expire.

``peers.session_expired`` is the state permissions were applied with (like ``posture_status``):
``refresh`` recomputes it from the clock (periodic job on the leader, every client contact,
settings changes) and re-applies permissions once when something changed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

MIN_DAYS, MAX_DAYS = 1, 180
MACHINE = "machine"  # enrollment_service.MACHINE
REASON = "session_expired"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the DateTime columns


def _naive(dt: datetime | None) -> datetime | None:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt is not None and dt.tzinfo is not None else dt


def _days(cfg) -> int | None:
    return getattr(cfg, "session_expiry_days", None) if cfg is not None else None


def enabled(cfg) -> bool:
    return bool(_days(cfg))


def applies(peer) -> bool:
    """People's devices: a road warrior of a person (not a machine identity), not exempt."""
    if peer.peer_type != "roadwarrior" or getattr(peer, "is_system", False) or peer.session_expiry_exempt:
        return False
    if peer.user_id is None:
        return False
    owner = peer.user
    return owner is not None and owner.auth_source != MACHINE


def expires_at(cfg, peer) -> datetime | None:
    started = _naive(peer.session_started_at)
    if not enabled(cfg) or started is None or not applies(peer):
        return None
    return started + timedelta(days=_days(cfg))


def due(cfg, peer, now: datetime | None = None) -> bool:
    """What the clock says now: the period is over, or an admin asked for a new sign-in."""
    if not enabled(cfg) or not applies(peer):
        return False
    if peer.session_started_at is None:
        return True
    return (now or _utcnow()) >= expires_at(cfg, peer)


def expired(cfg, peer) -> bool:
    """The device gets no access at all (routes, hub firewall, mesh): the applied state."""
    return bool(enabled(cfg) and peer.session_expired and applies(peer))


def _config(db):
    from app.models.server_config import ServerConfig
    return db.query(ServerConfig).first()


def _cut(db, peer, now: datetime) -> None:
    """This device's app sessions stop renewing and its sockets hear why (delivered on commit).

    Only refresh tokens bound to this device's key (sessions opened with a device-generated
    key, ``device_key``) are revoked: the person's other devices keep theirs. A token that cannot
    be tied to a device is left alone; the routes cut and the flags in /config and the heartbeat
    are enough. The event names this device, so a socket watching other devices stays open."""
    from app.models.refresh_token import RefreshToken
    from app.services import client_events
    from app.services.auth_service import CLIENT

    if peer.key_source == "client" and peer.public_key:
        db.query(RefreshToken).filter(RefreshToken.user_id == peer.user_id, RefreshToken.audience == CLIENT,
                                      RefreshToken.device_key == peer.public_key,
                                      RefreshToken.revoked_at.is_(None)).update({"revoked_at": now},
                                                                                synchronize_session=False)
    client_events.emit(db, client_events.SESSION_REVOKED, peer.user_id, peer.id, reason=REASON)


def _live(peer) -> bool:
    """Enabled, approved and not revoked: disabled or pending devices neither expire nor audit."""
    return bool(peer.is_enabled) and peer.approval_status != "pending" and peer.revoked_at is None

def apply_changes(db) -> None:
    """Routes, hub firewall and mesh follow the new state; a failure is logged (the next apply
    picks the saved state up)."""
    import logging

    from app.services import sync_service
    try:
        sync_service.apply_permission_changes(db)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Session expiry changed; applying permissions failed")


def _expire_row(db, peer, cfg, now: datetime) -> bool:
    """Mark the device expired only if the row still says so: a sign-in committed after the
    caller read the device (a newer ``session_started_at``) wins. True if this call expired it."""
    from sqlalchemy import or_

    from app.models.peer import Peer

    cutoff = now - timedelta(days=_days(cfg))
    taken = db.query(Peer).filter(
        Peer.id == peer.id, Peer.session_expired == False,  # noqa: E712
        or_(Peer.session_started_at.is_(None), Peer.session_started_at <= cutoff),
    ).update({"session_expired": True}, synchronize_session=False)
    return taken == 1


def refresh(db, peers=None, now: datetime | None = None, apply: bool = True) -> list[int]:
    """Recompute ``session_expired`` (every live road warrior by default). Newly expired devices
    are audited and cut; permissions are re-applied once if anything changed. Returns the ids."""
    from sqlalchemy.orm import joinedload

    from app.models.peer import Peer
    from app.services.audit_service import log as audit_log

    now = now or _utcnow()
    cfg = _config(db)
    if cfg is None:
        return []
    if peers is None:
        q = db.query(Peer).options(joinedload(Peer.user)).filter(
            Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None), Peer.is_enabled == True,  # noqa: E712
            Peer.approval_status != "pending")
        if not enabled(cfg):
            q = q.filter(Peer.session_expired == True)  # noqa: E712  only the ones to give back
        peers = q.all()
    expired_now, released = [], []
    for peer in peers:
        if not _live(peer):
            continue
        new = due(cfg, peer, now)
        if bool(peer.session_expired) == new:
            continue
        if new:
            if _expire_row(db, peer, cfg, now):
                _cut(db, peer, now)
                expired_now.append(peer)
        else:
            peer.session_expired = False
            released.append(peer)
    if not expired_now and not released:
        # (a lost race updated nothing)
        return []
    db.commit()
    for peer in expired_now:
        db.refresh(peer)
        audit_log(db, "device.session_expired", target_type="peer", target_id=peer.id,
                  details={"started_at": peer.session_started_at.isoformat() if peer.session_started_at else None,
                           "days": _days(cfg)})
    if apply:
        apply_changes(db)
    return [p.id for p in expired_now + released]


def start(db, peer, now: datetime | None = None) -> None:
    """A real sign-in from this device: its session starts now and its access comes back at once."""
    was = expired(_config(db), peer)
    peer.session_started_at = now or _utcnow()
    peer.session_expired = False
    db.commit()
    if was:
        apply_changes(db)


def require_login(db, peer, now: datetime | None = None) -> None:
    """An admin expires the device's session now: no access until the person signs in again."""
    now = now or _utcnow()
    was = expired(_config(db), peer)
    peer.session_started_at = None
    peer.session_expired = True
    _cut(db, peer, now)
    db.commit()
    if not was:
        apply_changes(db)


def enable(db, days: int | None, now: datetime | None = None) -> list[int]:
    """Set the period (None: off). Turning it on starts the clock of devices with no recorded
    session (those from before this feature), so they get a full period; then re-evaluate."""
    from app.models.peer import Peer

    now = now or _utcnow()
    cfg = _config(db)
    if cfg is None:
        return []
    was_on = enabled(cfg)
    cfg.session_expiry_days = days
    if days and not was_on:
        db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.session_started_at.is_(None),
                              Peer.session_expired == False).update(  # noqa: E712
            {"session_started_at": now}, synchronize_session=False)
    db.commit()
    db.expire_all()
    return refresh(db, now=now)


def expires_at_utc(cfg, peer) -> datetime | None:
    """``expires_at`` with an explicit UTC offset, for the APIs."""
    at = expires_at(cfg, peer)
    return at.replace(tzinfo=timezone.utc) if at is not None else None


def renews(db, peer, device_key: str | None) -> bool:
    """Does a sign-in with this key renew the device's session? With device approval on, only
    from the device itself (its approved key) or for a new device: another computer that knows
    the password does not renew the approved device's session."""
    from app.services import approval_service
    return (not approval_service.approval_required(db) or approval_service.is_new_pending(peer)
            or approval_service.bound(peer, device_key))
