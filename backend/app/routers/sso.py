"""Settings → Sign-in: OpenID Connect provider and the MFA requirement."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import oidc_service
from app.services.audit_service import log as audit_log
from app.utils import secret_box

router = APIRouter(prefix="/api/system/sso", tags=["sso"])


class SsoSettings(BaseModel):
    oidc_enabled: bool
    oidc_issuer: str | None
    oidc_client_id: str | None
    has_client_secret: bool
    oidc_button_label: str | None
    mfa_required: bool
    redirect_uri: str
    oidc_client_autoprovision: bool = True


class SsoUpdate(BaseModel):
    oidc_enabled: bool | None = None
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None  # "" clears it; omitted keeps it
    oidc_button_label: str | None = None
    mfa_required: bool | None = None
    oidc_client_autoprovision: bool | None = None

    @field_validator("oidc_issuer")
    @classmethod
    def https_issuer(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip().rstrip("/")
        if not v.startswith("https://"):
            raise ValueError("El issuer tiene que empezar con https://")
        return v


def _cfg(db: Session) -> ServerConfig:
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(409, "El servidor todavía no está configurado")
    return cfg


def _out(cfg: ServerConfig, request: Request) -> SsoSettings:
    return SsoSettings(
        oidc_enabled=cfg.oidc_enabled, oidc_issuer=cfg.oidc_issuer, oidc_client_id=cfg.oidc_client_id,
        has_client_secret=bool(cfg.oidc_client_secret), oidc_button_label=cfg.oidc_button_label,
        mfa_required=cfg.mfa_required, redirect_uri=str(request.url_for("oidc_callback")),
        oidc_client_autoprovision=cfg.oidc_client_autoprovision,
    )


@router.get("", response_model=SsoSettings)
def get_sso(request: Request, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return _out(_cfg(db), request)


@router.put("", response_model=SsoSettings)
def put_sso(body: SsoUpdate, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    cfg = _cfg(db)
    data = body.model_dump(exclude_unset=True)
    if data.get("mfa_required") and not admin.totp_enabled:
        raise HTTPException(409, "Activá primero tu propia verificación en dos pasos, o te quedás afuera")
    if "oidc_client_secret" in data:
        secret = data.pop("oidc_client_secret")
        cfg.oidc_client_secret = secret_box.encrypt(secret, secret_box.OIDC) if secret else None
    for k, v in data.items():
        setattr(cfg, k, v)
    # The app's SSO goes through the panel's callback (the one registered at the provider). Saved
    # with the provider fields only: flipping MFA from another address must not move it.
    if body.model_fields_set & {"oidc_enabled", "oidc_issuer", "oidc_client_id", "oidc_client_secret", "oidc_button_label"}:
        cfg.oidc_redirect_uri = str(request.url_for("oidc_callback"))
    if cfg.oidc_enabled and not (cfg.oidc_issuer and cfg.oidc_client_id):
        raise HTTPException(422, "Para activar SSO hacen falta el issuer y el client ID")
    db.commit()
    audit_log(db, "sso.settings", user_id=admin.id,
              details={k: v for k, v in body.model_dump(exclude_unset=True).items() if k != "oidc_client_secret"})
    return _out(cfg, request)


@router.post("/test")
def test_sso(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    cfg = _cfg(db)
    if not cfg.oidc_issuer:
        raise HTTPException(422, "Falta el issuer")
    try:
        meta = oidc_service.discovery(cfg.oidc_issuer)
    except oidc_service.OidcError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True, "authorization_endpoint": meta.get("authorization_endpoint"),
            "token_endpoint": meta.get("token_endpoint")}
