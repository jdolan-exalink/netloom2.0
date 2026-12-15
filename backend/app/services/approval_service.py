"""Device approval (``server_config.device_approval_required``).

With the setting on, a device created at login (or by an enrollment key that is not
preapproved) waits as ``approval_status="pending"`` and disabled, so nothing reaches WireGuard;
a login that brings a different public key for an approved device leaves the key in
``pending_public_key`` while the old key keeps working. An admin approves or rejects from the
dashboard. Key rotation from a signed-in device never asks.
"""
from __future__ import annotations

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services.audit_service import log as audit_log

APPROVED = "approved"
PENDING = "pending"


def approval_required(db: Session) -> bool:
    cfg = db.query(ServerConfig).first()
    return bool(cfg and cfg.device_approval_required)


def live_device_filter():
    """A user's current device: enabled, or a new device still waiting for approval."""
    return or_(Peer.is_enabled == True,  # noqa: E712
               and_(Peer.approval_status == PENDING, Peer.revoked_at.is_(None)))


def is_new_pending(peer: Peer) -> bool:
    return peer.approval_status == PENDING


def status_for_client(peer: Peer) -> str:
    return PENDING if is_new_pending(peer) or peer.pending_public_key else APPROVED


def mark_new_pending(db: Session, peer: Peer) -> None:
    """A device that never had access waits for an admin. No commit."""
    peer.approval_status = PENDING
    peer.is_enabled = False
    audit_log(db, "device.approval_requested", user_id=peer.user_id, target_type="peer", target_id=peer.id,
              details={"peer_name": peer.name, "reason": "new_device"}, org_id=peer.org_id)


class KeyRequestPending(ValueError):
    """A new device already waits for approval with another computer's key."""


def _valid(public_key: str) -> str:
    from app.utils.wg_keygen import is_valid_public_key

    public_key = (public_key or "").strip()
    if not is_valid_public_key(public_key):
        raise ValueError("Clave pública de WireGuard inválida")
    return public_key


def check_login_key(db: Session, public_key: str, own_peer_id: int | None) -> str:
    """Before anything is created: the key is valid and no other device has it (as its key or
    as a pending request). ``own_peer_id``: the caller's current device, if any."""
    public_key = _valid(public_key)
    q = db.query(Peer.id).filter(or_(Peer.public_key == public_key, Peer.pending_public_key == public_key))
    if own_peer_id is not None:
        q = q.filter(Peer.id != own_peer_id)
    if q.first():
        raise ValueError("Esa clave pública ya la usa otro equipo")
    return public_key


def bound(peer: Peer, device_key: str | None) -> bool:
    """The session was opened with this device's approved, device-generated key."""
    return (
        bool(device_key)
        and peer.key_source == "client"
        and peer.public_key == device_key
        and not is_new_pending(peer)
    )


def session_status(db: Session, peer: Peer, device_key: str | None) -> str:
    """What a client session sees: with approval on, only the session holding the approved key
    is "approved"; any other (another computer, a request under review) is "pending"."""
    if not approval_required(db):
        return status_for_client(peer)
    return APPROVED if bound(peer, device_key) else PENDING


def request_key(db: Session, peer: Peer, public_key: str) -> bool:
    """A login brought ``public_key``. Returns True if it now waits for approval.

    Same key as now: nothing to do (a request from another computer stays for the admin).
    A new device still pending: the first key is adopted (approving the device covers it); a
    different key later is refused with KeyRequestPending so the request under review is never
    swapped. Otherwise the key waits in ``pending_public_key``. Raises ValueError (invalid key,
    used by another device, the device's own server-generated public key).
    """
    from app.services.peer_service import adopt_client_key

    public_key = check_login_key(db, public_key, peer.id)
    if peer.public_key == public_key:
        if peer.key_source != "client":  # public, not proof of anything: never binds a session
            raise ValueError("Esa clave pública no sirve para este equipo: generá una propia")
        return False
    if is_new_pending(peer):
        if peer.key_source == "client":
            raise KeyRequestPending("Ya hay una solicitud de alta pendiente desde otra computadora")
        adopt_client_key(db, peer, public_key)
        return False
    if peer.pending_public_key != public_key:
        peer.pending_public_key = public_key
        audit_log(db, "device.approval_requested", user_id=peer.user_id, target_type="peer", target_id=peer.id,
                  details={"peer_name": peer.name, "reason": "new_key"}, org_id=peer.org_id)
        db.commit()
    return True


class ApprovalConflict(ValueError):
    """The pending key is used by another device by now."""


def _bump(db: Session, peer: Peer) -> None:
    """Make the device's next revision visible to its client (polling and real-time events)."""
    from app.services.sync_service import refresh_revisions

    peer.desired_config_hash = None  # a key swap does not change the client .conf digest
    db.commit()
    refresh_revisions(db)
    db.commit()


def approve(db: Session, peer: Peer, by_user_id: int) -> Peer:
    from datetime import datetime, timezone

    from app.services import wg_service

    if not is_new_pending(peer) and not peer.pending_public_key:
        raise ValueError("Este equipo no tiene nada pendiente de aprobación")
    details = {"peer_name": peer.name}
    if peer.pending_public_key:
        key = peer.pending_public_key
        if db.query(Peer.id).filter(Peer.public_key == key, Peer.id != peer.id).first():
            raise ApprovalConflict("La clave pendiente ya la usa otro equipo")
        peer.public_key = key
        peer.private_key = ""
        peer.key_source = "client"
        peer.key_rotated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        peer.pending_public_key = None
        details["new_key"] = True
    if is_new_pending(peer):
        peer.approval_status = APPROVED
        peer.is_enabled = True
        peer.revoked_at = None
        details["new_device"] = True
    audit_log(db, "device.approved", user_id=by_user_id, target_type="peer", target_id=peer.id,
              details=details, org_id=peer.org_id)
    _bump(db, peer)
    db.refresh(peer)
    wg_service.apply_config(db)
    return peer


def reject(db: Session, peer: Peer, by_user_id: int) -> Peer | None:
    """Drop the request. A new device is deleted (returns None); a new key is discarded."""
    if not is_new_pending(peer) and not peer.pending_public_key:
        raise ValueError("Este equipo no tiene nada pendiente de aprobación")
    details = {"peer_name": peer.name}
    if peer.pending_public_key:
        details["rejected_key"] = peer.pending_public_key
        peer.pending_public_key = None
    new_device = is_new_pending(peer)
    if new_device:
        details["new_device"] = True
    audit_log(db, "device.rejected", user_id=by_user_id, target_type="peer", target_id=peer.id,
              details=details, org_id=peer.org_id)
    if new_device:
        # The request goes away with the device: its key is free again, so the next login from
        # that computer files a new request instead of hitting "key already used".
        from app.services.peer_service import revoke_peer
        revoke_peer(db, peer)
        return None
    db.commit()
    db.refresh(peer)
    return peer
