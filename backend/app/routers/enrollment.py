import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.enrollment_key import EnrollmentKey
from app.models.user import User
from app.schemas.enrollment import (
    EnrollmentKeyCreate,
    EnrollmentKeyCreated,
    EnrollmentKeyResponse,
    EnrollmentQrCreate,
    EnrollmentQrCreated,
)
from app.services import enrollment_service
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/enrollment-keys", tags=["enrollment"])

# Host part of the client API URL: DNS name, IPv4 or bracketed IPv6 (same rule as the installers).
SAFE_HOST = re.compile(r"^([A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:.]+\])$")


def _client_api_host(db: Session) -> str:
    """Public host of the client API, safe to paste into a shell or a URI ("" if unknown).

    The server endpoint saved in Ajustes wins; NETLOOM_SERVER_ENDPOINT is the fallback
    (ignored while it is still the placeholder default).
    """
    from app.config import Settings, settings
    from app.models.server_config import ServerConfig

    cfg = db.query(ServerConfig).first()
    host = (cfg.endpoint if cfg and cfg.endpoint else "").strip()
    if not host and settings.server_endpoint != Settings.model_fields["server_endpoint"].default:
        host = (settings.server_endpoint or "").strip()
    if host.startswith("[") and "]" in host:
        host = host[: host.index("]") + 1]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    if host.count(":") > 1 and not host.startswith("["):
        host = f"[{host}]"  # bare IPv6 endpoint
    if not SAFE_HOST.match(host):
        host = ""  # the install commands paste this into shells: never anything but a host name or IP
    return host


def _client_api_url(db: Session) -> str | None:
    """https://<host>:<client API TLS port>; the port set in Ajustes wins over the .env default."""
    from app.config import settings
    from app.models.server_config import ServerConfig
    from app.serve import client_ports

    host = _client_api_host(db)
    if not host:
        return None
    cfg = db.query(ServerConfig).first()
    port = client_ports(settings, None, getattr(cfg, "api_https_port", None) if cfg else None)[1]
    return f"https://{host}:{port}"


@router.get("/install-info")
def install_info(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """What the install command needs: client API URL and the server certificate pins."""
    from app.config import settings
    from app.services.enrollment_service import certificate_pins

    cert_sha256, spki_pin = certificate_pins(settings.tls_cert_path)
    return {
        "client_api_url": _client_api_url(db),
        "cert_sha256": cert_sha256,
        "spki_pin": spki_pin,
        # GET {client_api_url}/api/v1/client/agent/{platform} and .../agent/install/{platform}
        "platforms": ["linux", "windows", "macos"],
    }


@router.post("/qr", response_model=EnrollmentQrCreated, status_code=status.HTTP_201_CREATED)
def create_qr_key(body: EnrollmentQrCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin),
                  org: OrgScope = Depends(current_org)):
    """A single-use, expiring key packed in a netloom://enroll URI for the mobile app (docs/CLIENT_API.md)."""
    from app.config import settings
    from app.services.enrollment_service import certificate_pins

    url = _client_api_url(db)
    if not url:
        raise HTTPException(status_code=409, detail="Falta el endpoint público del servidor (Ajustes → Servidor)")
    fingerprint, _ = certificate_pins(settings.tls_cert_path)
    if not fingerprint:
        raise HTTPException(status_code=409, detail="No se pudo leer el certificado TLS de la API de clientes")
    org_id = org.target()
    try:
        overlay = enrollment_service.usable_overlay(db, body.overlay_id, org_id)
        key, raw = enrollment_service.create_key(db, EnrollmentKeyCreate(
            name=body.name, reusable=False, max_uses=1, expires_in_hours=body.expires_in_hours,
            group_ids=body.group_ids, device_type=body.device_type, overlay_id=body.overlay_id,
        ), admin.id, org_id=org_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    server = url.removeprefix("https://")
    net = overlay.name if overlay is not None else ""
    uri = enrollment_service.enroll_uri(server, fingerprint, raw, net)
    audit_log(db, "enrollment_key.create", user_id=admin.id, target_type="enrollment_key", target_id=key.id,
              details={"name": key.name, "reusable": False, "max_uses": 1, "overlay_id": key.overlay_id, "qr": True})
    return {**enrollment_service.to_dict(key, db), "key": raw, "uri": uri, "server": server,
            "fingerprint": fingerprint, "net": net}


@router.get("", response_model=list[EnrollmentKeyResponse])
def list_keys(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    keys = scoped(db.query(EnrollmentKey), EnrollmentKey, org).order_by(EnrollmentKey.created_at.desc(), EnrollmentKey.id.desc()).all()
    return [enrollment_service.to_dict(k, db) for k in keys]


@router.post("", response_model=EnrollmentKeyCreated, status_code=status.HTTP_201_CREATED)
def create_key(body: EnrollmentKeyCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin),
               org: OrgScope = Depends(current_org)):
    try:
        key, raw = enrollment_service.create_key(db, body, admin.id, org_id=org.target())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    audit_log(db, "enrollment_key.create", user_id=admin.id, target_type="enrollment_key", target_id=key.id,
              details={"name": key.name, "reusable": key.reusable, "max_uses": key.max_uses,
                       "overlay_id": key.overlay_id})
    return {**enrollment_service.to_dict(key, db), "key": raw}


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_key(key_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin),
               org: OrgScope = Depends(current_org)):
    key = get_scoped_or_404(db, EnrollmentKey, key_id, org, "Clave no encontrada")
    enrollment_service.revoke_key(db, key)
    audit_log(db, "enrollment_key.revoke", user_id=admin.id, target_type="enrollment_key", target_id=key.id)
