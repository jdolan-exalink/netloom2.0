"""MDM/EDR integrations (docs/MDM-EDR.md): admin API and the webhook endpoint."""
import json
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_superadmin
from app.models.device_integration import DeviceIntegration
from app.models.user import User
from app.services import mdm_service
from app.services.audit_service import log as audit_log
from app.utils import secret_box

router = APIRouter(prefix="/api/system/device-integrations", tags=["mdm-edr"])
push_router = APIRouter(prefix="/api/v1/device-compliance", tags=["mdm-edr"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

# Non-secret settings each provider needs.
REQUIRED = {"intune": ("tenant_id", "client_id"), "crowdstrike": ("client_id", "base_url"),
            "sentinelone": ("base_url",), "webhook": ()}


def _check_config(provider: str, config: dict) -> dict:
    keys = REQUIRED[provider]
    out = {}
    for k in keys:
        v = config.get(k)
        if not isinstance(v, str) or not v.strip() or len(v) > 200:
            raise ValueError(f"Falta {k}")
        out[k] = v.strip()
    if "base_url" in out:
        u = urlparse(out["base_url"])
        if u.scheme != "https" or not u.hostname:
            raise ValueError("La URL tiene que ser https://")
        out["base_url"] = out["base_url"].rstrip("/")
    return out


class IntegrationCreate(BaseModel):
    provider: Literal["intune", "crowdstrike", "sentinelone", "webhook"]
    name: Name
    config: dict = Field(default_factory=dict)
    secret: Short | None = None
    enabled: bool = True

    @model_validator(mode="after")
    def _valid(self):
        self.config = _check_config(self.provider, self.config)
        if self.provider in mdm_service.PULL and not self.secret:
            raise ValueError("Falta el secreto (client secret o API token)")
        return self


class IntegrationUpdate(BaseModel):
    name: Name | None = None
    config: dict | None = None
    secret: Short | None = None  # missing: keep the stored one
    enabled: bool | None = None


class IntegrationOut(BaseModel):
    id: int
    provider: str
    name: str
    enabled: bool
    config: dict
    has_secret: bool
    last_sync_at: datetime | None
    last_error: str | None
    device_count: int


class IntegrationCreated(IntegrationOut):
    token: str | None = None  # webhook: shown once


def _out(i: DeviceIntegration, token: str | None = None) -> IntegrationCreated:
    return IntegrationCreated(id=i.id, provider=i.provider, name=i.name, enabled=i.enabled,
                              config=json.loads(i.config or "{}"), has_secret=bool(i.secret),
                              last_sync_at=i.last_sync_at, last_error=i.last_error,
                              device_count=i.device_count, token=token)


def _get(db: Session, iid: int) -> DeviceIntegration:
    i = db.get(DeviceIntegration, iid)
    if i is None:
        raise HTTPException(404, "Integración no encontrada")
    return i


def _changed(db: Session) -> None:
    db.info.pop("mdm_any_enabled", None)


@router.get("", response_model=list[IntegrationOut], response_model_exclude={"token"})
def list_integrations(db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    return [_out(i) for i in db.query(DeviceIntegration).order_by(DeviceIntegration.id).all()]


@router.post("", response_model=IntegrationCreated, status_code=201, response_model_exclude_none=False)
def create_integration(body: IntegrationCreate, db: Session = Depends(get_db), admin: User = Depends(require_superadmin)):
    token = None
    if body.provider == mdm_service.WEBHOOK:
        integ, token = mdm_service.create_webhook(db, body.name)
        integ.enabled = body.enabled
    else:
        integ = DeviceIntegration(provider=body.provider, name=body.name, enabled=body.enabled,
                                  config=json.dumps(body.config),
                                  secret=secret_box.encrypt(body.secret, secret_box.MDM))
        db.add(integ)
    db.commit()
    _changed(db)
    audit_log(db, "mdm.integration_created", user_id=admin.id, target_type="device_integration",
              target_id=integ.id, details={"provider": integ.provider, "name": integ.name})
    out = _out(integ, token)
    if token is None:
        return out.model_dump(exclude={"token"})
    return out


@router.put("/{iid}", response_model=IntegrationOut)
def update_integration(iid: int, body: IntegrationUpdate, db: Session = Depends(get_db),
                       admin: User = Depends(require_superadmin)):
    integ = _get(db, iid)
    data = body.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        integ.name = data["name"]
    if data.get("enabled") is not None:
        integ.enabled = data["enabled"]
    if data.get("config") is not None:
        try:
            new = _check_config(integ.provider, data["config"])
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        old = json.loads(integ.config or "{}")
        if new.get("base_url") != old.get("base_url") and not data.get("secret"):
            # The stored secret only ever goes to the host it was given for.
            raise HTTPException(422, "Al cambiar la URL volvé a cargar el secreto")
        integ.config = json.dumps(new)
    if data.get("secret") and integ.provider in mdm_service.PULL:
        integ.secret = secret_box.encrypt(data["secret"], secret_box.MDM)
    db.commit()
    _changed(db)
    audit_log(db, "mdm.integration_updated", user_id=admin.id, target_type="device_integration", target_id=integ.id,
              details={k: v for k, v in data.items() if k != "secret"} | ({"secret": "changed"} if data.get("secret") else {}))
    mdm_service._reevaluate(db, mdm_service._utcnow())  # enabling/disabling changes verdicts
    return _out(integ)


@router.delete("/{iid}", status_code=204)
def delete_integration(iid: int, db: Session = Depends(get_db), admin: User = Depends(require_superadmin)):
    integ = _get(db, iid)
    name = integ.name
    from app.models.device_integration import DeviceComplianceRecord
    db.query(DeviceComplianceRecord).filter(DeviceComplianceRecord.integration_id == iid).delete()
    db.delete(integ)
    db.commit()
    _changed(db)
    audit_log(db, "mdm.integration_deleted", user_id=admin.id, target_type="device_integration", target_id=iid,
              details={"name": name})
    mdm_service._reevaluate(db, mdm_service._utcnow())


@router.post("/{iid}/sync", response_model=IntegrationOut)
def sync_now(iid: int, db: Session = Depends(get_db), admin: User = Depends(require_superadmin)):
    integ = _get(db, iid)
    if integ.provider not in mdm_service.PULL:
        raise HTTPException(409, "Un webhook no se sincroniza: la herramienta envía los equipos")
    mdm_service.sync(db, integ)
    audit_log(db, "mdm.integration_synced", user_id=admin.id, target_type="device_integration", target_id=integ.id,
              details={"ok": integ.last_error is None, "devices": integ.device_count})
    return _out(integ)


@router.post("/{iid}/token")
def rotate_token(iid: int, db: Session = Depends(get_db), admin: User = Depends(require_superadmin)):
    integ = _get(db, iid)
    if integ.provider != mdm_service.WEBHOOK:
        raise HTTPException(409, "Solo los webhooks tienen token")
    token = mdm_service.rotate_token(db, integ)
    audit_log(db, "mdm.token_rotated", user_id=admin.id, target_type="device_integration", target_id=integ.id)
    return {"token": token}


class PushedDevice(BaseModel):
    id: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    hostname: str | None = Field(None, max_length=255)
    serial_number: str | None = Field(None, max_length=128)
    compliant: bool
    detail: str | None = Field(None, max_length=200)


class PushBody(BaseModel):
    devices: list[PushedDevice] = Field(default_factory=list, max_length=mdm_service.MAX_PUSH)


@push_router.post("")
def push_devices(body: PushBody, request: Request, db: Session = Depends(get_db)):
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    integ = mdm_service.webhook_for(db, token)
    if integ is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token inválido", headers={"WWW-Authenticate": "Bearer"})
    devices = [mdm_service.Device(d.id, d.hostname, d.serial_number, d.compliant, d.detail) for d in body.devices]
    return {"received": mdm_service.ingest(db, integ, devices)}
