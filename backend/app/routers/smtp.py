"""Settings → Server → Email (SMTP): optional outgoing mail for invitations.

Global settings: under /api/system, so only superadmins reach them (services/rbac.py).
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.invitation import normalize_email
from app.services import mail_service
from app.services.audit_service import log as audit_log
from app.utils import secret_box

router = APIRouter(prefix="/api/system/smtp", tags=["smtp"])

TlsMode = Literal["starttls", "tls", "none"]


class SmtpSettings(BaseModel):
    host: Optional[str]
    port: int
    tls: str
    username: Optional[str]
    has_password: bool
    from_address: Optional[str]
    configured: bool


class SmtpUpdate(BaseModel):
    host: Optional[str] = None  # "" or null clears it (email off)
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    tls: Optional[TlsMode] = None
    username: Optional[str] = None
    password: Optional[str] = None  # "" clears it; omitted keeps it
    from_address: Optional[str] = None

    @field_validator("host", "username", "from_address")
    @classmethod
    def _strip(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        if any(c in v for c in "\r\n"):
            raise ValueError("Sin saltos de línea")
        return v or None


class SmtpTest(BaseModel):
    to: str

    @field_validator("to")
    @classmethod
    def _email(cls, v: str) -> str:
        return normalize_email(v)


def _cfg(db: Session) -> ServerConfig:
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(409, "El servidor todavía no está configurado")
    return cfg


def _out(cfg: ServerConfig) -> SmtpSettings:
    return SmtpSettings(
        host=cfg.smtp_host, port=cfg.smtp_port or 587, tls=cfg.smtp_tls or "starttls",
        username=cfg.smtp_username, has_password=bool(cfg.smtp_password), from_address=cfg.smtp_from,
        configured=mail_service.configured(cfg),
    )


@router.get("", response_model=SmtpSettings)
def get_smtp(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _out(_cfg(db))


@router.put("", response_model=SmtpSettings)
def put_smtp(body: SmtpUpdate, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    data = body.model_dump(exclude_unset=True)
    if data.get("from_address"):
        # "NetLoom <vpn@acme.com>" or a bare address.
        addr = data["from_address"].rsplit("<", 1)[-1].rstrip(">").strip()
        try:
            normalize_email(addr)
        except ValueError:
            raise HTTPException(422, "El remitente no es un email válido") from None
    if "password" in data:
        secret = data.pop("password")
        cfg.smtp_password = secret_box.encrypt(secret, secret_box.SMTP) if secret else None
    mapping = {"host": "smtp_host", "port": "smtp_port", "tls": "smtp_tls", "username": "smtp_username",
               "from_address": "smtp_from"}
    for k, v in data.items():
        if k == "port" and v is None:
            continue
        if k == "tls" and v is None:
            continue
        setattr(cfg, mapping[k], v)
    db.commit()
    audit_log(db, "smtp.settings", user_id=admin.id,
              details={k: v for k, v in body.model_dump(exclude_unset=True).items() if k != "password"}
              | ({"password": "changed"} if "password" in body.model_fields_set else {}),
              ip_address=request.client.host if request.client else None)
    return _out(cfg)


@router.post("/test")
def test_smtp(body: SmtpTest, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    if not mail_service.configured(cfg):
        raise HTTPException(422, "Completá el servidor y el remitente")
    try:
        mail_service.send(
            cfg, body.to, "NetLoom: email de prueba / test email",
            "Si recibiste este email, NetLoom puede enviar invitaciones.\n"
            "If you received this email, NetLoom can send invitations.\n",
        )
    except mail_service.MailError as e:
        audit_log(db, "smtp.test", user_id=admin.id, details={"to": body.to, "ok": False, "error": str(e)[:200]})
        raise HTTPException(502, str(e)) from e
    audit_log(db, "smtp.test", user_id=admin.id, details={"to": body.to, "ok": True},
              ip_address=request.client.host if request.client else None)
    return {"ok": True}
