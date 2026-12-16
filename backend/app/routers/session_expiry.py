"""Access → Posture → Session expiry (docs/CLIENT_API.md, "Session expiry")."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import session_expiry_service as sx
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/system/session-expiry", tags=["session-expiry"])

PREVIEW_DAYS = 30


class SessionExpirySettings(BaseModel):
    days: int | None  # None: off
    devices: int  # people's devices it applies to (not exempt)
    expired: int  # of those, expired now
    would_expire: int  # expired right away with the previewed period (?days=N, else the current one or 30)


class SessionExpiryUpdate(BaseModel):
    days: int | None = Field(None, ge=sx.MIN_DAYS, le=sx.MAX_DAYS)


def _cfg(db: Session) -> ServerConfig:
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(409, "El servidor todavía no está configurado")
    return cfg


def _out(db: Session, cfg: ServerConfig, preview: int | None = None) -> SessionExpirySettings:
    from types import SimpleNamespace

    days = preview or cfg.session_expiry_days or PREVIEW_DAYS
    preview_cfg = SimpleNamespace(session_expiry_days=days)
    on = sx.enabled(cfg)
    devices = expired = would = 0
    for peer in db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None)).all():
        if not sx.applies(peer):
            continue
        devices += 1
        expired += sx.expired(cfg, peer)
        # Turning it on starts the clock of devices with no recorded session (sx.enable).
        if peer.session_started_at is not None or (on and peer.session_expired):
            would += sx.due(preview_cfg, peer)
    return SessionExpirySettings(days=cfg.session_expiry_days, devices=devices, expired=expired, would_expire=would)


@router.get("", response_model=SessionExpirySettings)
def get_session_expiry(days: int | None = Query(None, ge=sx.MIN_DAYS, le=sx.MAX_DAYS),
                       db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _out(db, _cfg(db), days)


@router.put("", response_model=SessionExpirySettings)
def put_session_expiry(body: SessionExpiryUpdate, db: Session = Depends(get_db),
                       admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    before = cfg.session_expiry_days
    sx.enable(db, body.days)
    audit_log(db, "session_expiry.settings", user_id=admin.id, details={"from": before, "to": body.days})
    return _out(db, cfg)
