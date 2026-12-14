import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.enrollment_key import EnrollmentKey
from app.models.user import User
from app.schemas.enrollment import EnrollmentKeyCreate, EnrollmentKeyCreated, EnrollmentKeyResponse
from app.services import enrollment_service
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/enrollment-keys", tags=["enrollment"])

# Host part of the client API URL: DNS name, IPv4 or bracketed IPv6 (same rule as the installers).
SAFE_HOST = re.compile(r"^([A-Za-z0-9.-]{1,253}|\[[0-9A-Fa-f:.]+\])$")


@router.get("/install-info")
def install_info(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """What the install command needs: client API URL and the server certificate pins."""
    from app.config import settings
    from app.models.server_config import ServerConfig
    from app.services.enrollment_service import certificate_pins

    cfg = db.query(ServerConfig).first()
    host = (cfg.endpoint if cfg and cfg.endpoint else "").strip()
    if host.startswith("[") and "]" in host:
        host = host[: host.index("]") + 1]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    if host.count(":") > 1 and not host.startswith("["):
        host = f"[{host}]"  # bare IPv6 endpoint
    if not SAFE_HOST.match(host):
        host = ""  # the install commands paste this into shells: never anything but a host name or IP
    cert_sha256, spki_pin = certificate_pins(settings.tls_cert_path)
    return {
        "client_api_url": f"https://{host}:{settings.client_api_tls_port}" if host else None,
        "cert_sha256": cert_sha256,
        "spki_pin": spki_pin,
        # GET {client_api_url}/api/v1/client/agent/{platform} and .../agent/install/{platform}
        "platforms": ["linux", "windows", "macos"],
    }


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
