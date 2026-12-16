"""Event export to SIEMs (docs/SIEM.md): destinations, test and status. Superadmin only."""
import ipaddress
import json
import re
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_superadmin
from app.models.event_export import EventExportDestination
from app.models.organization import Organization
from app.models.user import User
from app.services import event_export_service as svc
from app.services.audit_service import log as audit_log
from app.services.event_export_transport import SIGNATURE_HEADER, blocked_address
from app.utils import secret_box

router = APIRouter(prefix="/api/system/event-export", tags=["event-export"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Secret = Annotated[str, StringConstraints(max_length=4096)]

_TOKEN = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
_RESERVED_HEADERS = {"host", "content-length", "content-type", "transfer-encoding", "connection", "user-agent",
                     SIGNATURE_HEADER.lower()}
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,253}$|^\[?[0-9A-Fa-f:.]+\]?$")
_PREFIX = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def _check_host(host: str) -> None:
    """Literal addresses (and localhost) are refused right away; names are checked again on every send."""
    h = host.strip("[]").lower().rstrip(".")
    if h == "localhost" or h.endswith(".localhost"):
        raise ValueError("Esa dirección no está permitida (no permitida: loopback)")
    try:
        ipaddress.ip_address(h)
    except ValueError:
        return
    if blocked_address(h):
        raise ValueError("Esa dirección no está permitida (no permitida: loopback, link-local o similar)")


class WebhookConfig(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    header_name: str | None = None
    format: Literal["json", "ndjson"] = "json"

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        u = urlsplit(v)
        if u.scheme != "https" or not u.hostname or any(c in v for c in " \r\n\t"):
            raise ValueError("La URL tiene que ser https://host/…")
        if u.username is not None or u.password is not None:
            raise ValueError("Sin usuario ni contraseña en la URL: usá el encabezado de autenticación")
        _check_host(u.hostname)
        return v

    @field_validator("header_name")
    @classmethod
    def _header(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if not _TOKEN.match(v) or v.lower() in _RESERVED_HEADERS:
            raise ValueError("Nombre de encabezado inválido")
        return v


class SyslogConfig(BaseModel):
    host: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=253)]
    port: int = Field(ge=1, le=65535)
    transport: Literal["udp", "tcp", "tls"] = "udp"
    format: Literal["json", "cef"] = "json"
    facility: int = Field(default=13, ge=0, le=23)
    ca_pem: str | None = Field(default=None, max_length=20000)

    @field_validator("host")
    @classmethod
    def _host(cls, v: str) -> str:
        if not _HOST.match(v):
            raise ValueError("Host inválido")
        _check_host(v)
        return v

    @field_validator("ca_pem")
    @classmethod
    def _ca(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        if "-----BEGIN CERTIFICATE-----" not in v:
            raise ValueError("La CA tiene que ser un certificado PEM")
        return v.strip()


CONFIGS = {svc.WEBHOOK: WebhookConfig, svc.SYSLOG: SyslogConfig}


def _check_config(kind: str, config: dict) -> dict:
    try:
        cfg = CONFIGS[kind].model_validate(config).model_dump()
    except ValidationError as e:
        msg = "; ".join(str(err.get("msg", "")).removeprefix("Value error, ") for err in e.errors())
        raise HTTPException(422, msg or "Configuración inválida") from None
    if kind == svc.SYSLOG and cfg["transport"] != "tls":
        cfg["ca_pem"] = None
    return cfg


def _prefixes(v: list[str] | None) -> list[str] | None:
    if v is None:
        return None
    out = []
    for p in v:
        p = p.strip()
        if not p:
            continue
        if not _PREFIX.match(p):
            raise ValueError(f"Prefijo inválido: {p[:64]}")
        if p not in out:
            out.append(p)
    return out or None


class Filters(BaseModel):
    org_ids: list[int] | None = Field(default=None, max_length=500)
    action_prefixes: list[str] | None = Field(default=None, max_length=50)
    connection_events: bool | None = None

    @field_validator("action_prefixes")
    @classmethod
    def _p(cls, v):
        return _prefixes(v)

    @field_validator("org_ids")
    @classmethod
    def _o(cls, v):
        if v is None:
            return None  # every organization
        if not v:
            raise ValueError("Elegí al menos una organización, o null para todas")
        return sorted(set(v))


class DestinationCreate(Filters):
    name: Name
    kind: Literal["webhook", "syslog"]
    enabled: bool = True
    config: dict
    header_value: Secret | None = None
    hmac_secret: Secret | None = None
    connection_events: bool = False


class DestinationUpdate(Filters):
    name: Name | None = None
    enabled: bool | None = None
    config: dict | None = None
    header_value: Secret | None = None  # omitted: keep; "": clear
    hmac_secret: Secret | None = None


class DestinationStatus(BaseModel):
    last_success_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    queued: int
    failed: int
    dropped: int


class DestinationOut(BaseModel):
    id: int
    name: str
    kind: str
    enabled: bool
    config: dict
    has_header_value: bool
    has_hmac_secret: bool
    org_ids: list[int] | None
    action_prefixes: list[str] | None
    connection_events: bool
    created_at: datetime
    status: DestinationStatus


def _origin(url: str) -> str:
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, "", "", ""))


def masked_url(url: str) -> str:
    """scheme://host[:port], plus "/…" when there is a path or query: a token there stays private."""
    u = urlsplit(url)
    rest = (u.path not in ("", "/")) or bool(u.query) or bool(u.fragment)
    return _origin(url) + ("/…" if rest else "")


def _public_config(d: EventExportDestination) -> dict:
    cfg = svc.config_of(d)
    if cfg.get("url"):
        cfg["url"] = masked_url(cfg["url"])
    return cfg


def _out(db: Session, d: EventExportDestination) -> DestinationOut:
    return DestinationOut(
        id=d.id, name=d.name, kind=d.kind, enabled=d.enabled, config=_public_config(d),
        has_header_value=bool(d.header_value), has_hmac_secret=bool(d.hmac_secret),
        org_ids=json.loads(d.org_ids) if d.org_ids else None,
        action_prefixes=json.loads(d.action_prefixes) if d.action_prefixes else None,
        connection_events=d.connection_events, created_at=d.created_at,
        status=DestinationStatus(**svc.status(db, d)),
    )


def _get(db: Session, did: int) -> EventExportDestination:
    d = db.get(EventExportDestination, did)
    if d is None:
        raise HTTPException(404, "Destino no encontrado")
    return d


def _check_orgs(db: Session, org_ids: list[int] | None) -> None:
    if not org_ids:
        return
    found = {o for (o,) in db.query(Organization.id).filter(Organization.id.in_(org_ids)).all()}
    if missing := [o for o in org_ids if o not in found]:
        raise HTTPException(422, f"Organizaciones inexistentes: {missing}")


def _check_header(kind: str, cfg: dict, header_value: str | None) -> None:
    if not header_value:
        return
    if kind != svc.WEBHOOK or not cfg.get("header_name"):
        raise HTTPException(422, "El valor del encabezado necesita un nombre de encabezado")
    if any(c in header_value for c in "\r\n\0"):
        raise HTTPException(422, "El valor del encabezado no puede tener saltos de línea")


def _seal(value: str | None) -> str | None:
    return secret_box.encrypt(value, secret_box.SIEM) if value else None


def _safe_config(cfg: dict) -> dict:
    """What the audit log keeps of a config: the URL's scheme, host and port only (a path or
    query may carry a token), no CA blob."""
    out = {k: v for k, v in cfg.items() if k != "ca_pem"}
    if out.get("url"):
        out["url"] = _origin(out["url"])
    if cfg.get("ca_pem"):
        out["ca_pem"] = "set"
    return out


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/destinations", response_model=list[DestinationOut])
def list_destinations(db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    return [_out(db, d) for d in db.query(EventExportDestination).order_by(EventExportDestination.id).all()]


@router.post("/destinations", response_model=DestinationOut, status_code=201)
def create_destination(body: DestinationCreate, request: Request, db: Session = Depends(get_db),
                       admin: User = Depends(require_superadmin)):
    cfg = _check_config(body.kind, body.config)
    _check_orgs(db, body.org_ids)
    _check_header(body.kind, cfg, body.header_value)
    if body.kind != svc.WEBHOOK and body.hmac_secret:
        raise HTTPException(422, "La firma HMAC es solo para webhooks")
    d = EventExportDestination(
        name=body.name, kind=body.kind, enabled=body.enabled, config=json.dumps(cfg),
        header_value=_seal(body.header_value), hmac_secret=_seal(body.hmac_secret),
        org_ids=json.dumps(body.org_ids) if body.org_ids else None,
        action_prefixes=json.dumps(body.action_prefixes) if body.action_prefixes else None,
        connection_events=bool(body.connection_events),
    )
    db.add(d)
    db.commit()
    details = {"name": d.name, "kind": d.kind, "enabled": d.enabled, "config": _safe_config(cfg),
               "org_ids": body.org_ids, "action_prefixes": body.action_prefixes,
               "connection_events": d.connection_events}
    details |= {k: "set" for k in ("header_value", "hmac_secret") if getattr(body, k)}
    audit_log(db, "siem.destination_created", user_id=admin.id, target_type="event_export_destination",
              target_id=d.id, details=details, ip_address=_ip(request))
    return _out(db, d)


@router.put("/destinations/{did}", response_model=DestinationOut)
def update_destination(did: int, body: DestinationUpdate, request: Request, db: Session = Depends(get_db),
                       admin: User = Depends(require_superadmin)):
    d = _get(db, did)
    data = body.model_dump(exclude_unset=True)
    cfg = svc.config_of(d)
    if data.get("config") is not None:
        incoming = dict(data["config"])
        if d.kind == svc.WEBHOOK:
            # The URL is write-only (it may carry a token): omitted, empty or sent back masked
            # keeps the stored one.
            url = (incoming.get("url") or "").strip()
            if not url or url == masked_url(cfg.get("url", "")):
                incoming["url"] = cfg.get("url", "")
        new = _check_config(d.kind, incoming)
        if d.kind == svc.WEBHOOK and d.header_value and "header_value" not in data:
            old_u, new_u = urlsplit(cfg.get("url", "")), urlsplit(new["url"])
            if (old_u.hostname, old_u.port) != (new_u.hostname, new_u.port):
                # The stored secret only ever goes to the host it was given for.
                raise HTTPException(422, "Al cambiar el host de la URL volvé a cargar el valor del encabezado")
        cfg = new
    if "org_ids" in data:
        _check_orgs(db, data["org_ids"])
    if data.get("header_value"):
        _check_header(d.kind, cfg, data["header_value"])
    elif d.header_value and "header_value" not in data and not cfg.get("header_name"):
        d.header_value = None  # no header name: the value has nowhere to go
    if data.get("hmac_secret") and d.kind != svc.WEBHOOK:
        raise HTTPException(422, "La firma HMAC es solo para webhooks")

    if data.get("name") is not None:
        d.name = data["name"]
    if data.get("enabled") is not None:
        d.enabled = data["enabled"]
    if data.get("connection_events") is not None:
        d.connection_events = data["connection_events"]
    if "config" in data and data["config"] is not None:
        d.config = json.dumps(cfg)
    if "org_ids" in data:
        d.org_ids = json.dumps(data["org_ids"]) if data["org_ids"] else None
    if "action_prefixes" in data:
        d.action_prefixes = json.dumps(data["action_prefixes"]) if data["action_prefixes"] else None
    for key in ("header_value", "hmac_secret"):
        if key in data:
            setattr(d, key, _seal(data[key]))
    db.commit()

    details = {k: v for k, v in data.items() if k not in ("header_value", "hmac_secret", "config")}
    if "config" in data and data["config"] is not None:
        details["config"] = _safe_config(cfg)
    for key in ("header_value", "hmac_secret"):
        if key in data:
            details[key] = "changed" if data[key] else "cleared"
    audit_log(db, "siem.destination_updated", user_id=admin.id, target_type="event_export_destination",
              target_id=d.id, details=details, ip_address=_ip(request))
    return _out(db, d)


@router.delete("/destinations/{did}", status_code=204)
def delete_destination(did: int, request: Request, db: Session = Depends(get_db),
                       admin: User = Depends(require_superadmin)):
    d = _get(db, did)
    name, kind = d.name, d.kind
    svc.delete_destination(db, d)
    audit_log(db, "siem.destination_deleted", user_id=admin.id, target_type="event_export_destination",
              target_id=did, details={"name": name, "kind": kind}, ip_address=_ip(request))


@router.post("/destinations/{did}/test")
def test_destination(did: int, request: Request, db: Session = Depends(get_db),
                     admin: User = Depends(require_superadmin)):
    d = _get(db, did)
    error = svc.send_test(db, d, admin)
    audit_log(db, "siem.destination_tested", user_id=admin.id, target_type="event_export_destination",
              target_id=did, details={"ok": error is None} | ({"error": error} if error else {}),
              ip_address=_ip(request))
    return {"ok": error is None, "error": error}


@router.get("/destinations/{did}/status", response_model=DestinationStatus)
def destination_status(did: int, db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    return svc.status(db, _get(db, did))
