"""Settings → Server → Device posture (docs/CLIENT_API.md, "Device posture")."""
import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import posture_service
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/system/posture", tags=["posture"])


class PostureSettings(BaseModel):
    mode: str
    disk_encryption: bool
    antivirus: bool
    firewall: bool
    managed: bool = False  # at least one MDM/EDR integration says the device is compliant
    min_os: dict[str, str]
    counts: dict[str, int]
    would_quarantine: int  # people's devices in quarantine if the mode were "enforce" now


class PostureUpdate(BaseModel):
    mode: str | None = None
    disk_encryption: bool | None = None
    antivirus: bool | None = None
    firewall: bool | None = None
    managed: bool | None = None
    min_os: dict[str, str] | None = None  # "" or a missing platform: no minimum

    @field_validator("mode")
    @classmethod
    def _mode(cls, v):
        if v is not None and v not in posture_service.MODES:
            raise ValueError("El modo es warn o enforce")
        return v

    @field_validator("min_os")
    @classmethod
    def _min_os(cls, v):
        if v is None:
            return v
        out = {}
        for platform, version in v.items():
            if platform not in posture_service.PLATFORMS:
                raise ValueError(f"Plataforma desconocida: {platform}")
            version = (version or "").strip()
            if version and not posture_service.VERSION_RE.match(version):
                raise ValueError(f"Versión inválida para {platform}: usá números separados por puntos")
            if version:
                out[platform] = version
        return out


def _cfg(db: Session) -> ServerConfig:
    from fastapi import HTTPException
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(409, "El servidor todavía no está configurado")
    return cfg


def _out(db: Session, cfg: ServerConfig) -> PostureSettings:
    counts = {posture_service.OK: 0, posture_service.FAILING: 0, posture_service.UNKNOWN: 0}
    would = 0
    peers = db.query(Peer).filter(Peer.peer_type == "roadwarrior", Peer.revoked_at.is_(None)).all()
    for peer in peers:
        if not posture_service.applies(peer):
            continue
        status = peer.posture_status if peer.posture_status in counts else posture_service.UNKNOWN
        counts[status] += 1
        would += status != posture_service.OK
    return PostureSettings(
        mode=cfg.posture_mode, disk_encryption=cfg.posture_disk_encryption, antivirus=cfg.posture_antivirus,
        firewall=cfg.posture_firewall, managed=cfg.posture_managed, min_os=posture_service.min_os(cfg), counts=counts, would_quarantine=would,
    )


@router.get("", response_model=PostureSettings)
def get_posture(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _out(db, _cfg(db))


@router.put("", response_model=PostureSettings)
def put_posture(body: PostureUpdate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    data = body.model_dump(exclude_unset=True)
    fields = {"mode": "posture_mode", "disk_encryption": "posture_disk_encryption",
              "antivirus": "posture_antivirus", "firewall": "posture_firewall", "managed": "posture_managed"}
    for key, column in fields.items():
        if data.get(key) is not None:
            setattr(cfg, column, data[key])
    if "min_os" in data:
        cfg.posture_min_os = json.dumps(data["min_os"] or {}) if data["min_os"] else None
    db.commit()
    audit_log(db, "posture.settings", user_id=admin.id, details=data)
    # Requirements or mode changed: every device now, not at its next heartbeat.
    posture_service.refresh(db, apply=False)
    posture_service.apply_changes(db)
    return _out(db, cfg)
