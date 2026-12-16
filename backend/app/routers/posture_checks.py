"""Acceso → Postura → Checks por regla (docs/CLIENT_API.md, "Device posture")."""
import json

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.models.posture_check import PostureCheck
from app.models.user import User
from app.services import posture_check_service, posture_service
from app.services.audit_service import diff as audit_diff, log as audit_log, snapshot as audit_snapshot
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped

router = APIRouter(prefix="/api/posture-checks", tags=["posture"])

AUDIT_FIELDS = ("name", "description", "min_os", "disk_encryption", "antivirus", "firewall", "managed", "location",
                "network", "processes")


class _Fields(BaseModel):
    @field_validator("name", check_fields=False)
    @classmethod
    def _name(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("El nombre no puede estar vacío")
        return v

    @field_validator("min_os", check_fields=False)
    @classmethod
    def _min_os(cls, v):
        return v if v is None else posture_service.clean_min_os(v)

    # location: {"action": "allow"|"deny", "countries": ["AR"]}; network: {"public": {"action", "cidrs"},
    # "local": {...}}; processes: {"windows": [...], "macos": [...], "linux": [...]}. Null or empty: none.
    @field_validator("location", check_fields=False)
    @classmethod
    def _location(cls, v):
        return posture_service.clean_location(v)

    @field_validator("network", check_fields=False)
    @classmethod
    def _network(cls, v):
        return posture_service.clean_network(v)

    @field_validator("processes", check_fields=False)
    @classmethod
    def _processes(cls, v):
        return v if v is None else posture_service.clean_processes(v)


class PostureCheckCreate(_Fields):
    name: str = Field(max_length=80)
    description: str | None = None
    min_os: dict[str, str] = {}
    disk_encryption: bool = False
    antivirus: bool = False
    firewall: bool = False
    managed: bool = False
    location: dict | None = None
    network: dict | None = None
    processes: dict = {}


class PostureCheckUpdate(_Fields):
    name: str | None = Field(default=None, max_length=80)
    description: str | None = None
    min_os: dict[str, str] | None = None
    disk_encryption: bool | None = None
    antivirus: bool | None = None
    firewall: bool | None = None
    managed: bool | None = None
    location: dict | None = None  # null: the requirement goes away
    network: dict | None = None
    processes: dict | None = None


class PostureCheckOut(BaseModel):
    id: int
    org_id: int
    name: str
    description: str | None
    min_os: dict[str, str]
    disk_encryption: bool
    antivirus: bool
    firewall: bool
    managed: bool
    location: dict | None
    network: dict | None
    processes: dict[str, list[str]]
    rule_count: int  # allow rules (policies and matrix cells) that require it
    failing_devices: int  # people's devices that do not pass it (no report counts as failing)


def _out(db: Session, checks: list[PostureCheck]) -> list[PostureCheckOut]:
    rules = posture_check_service.rule_counts(db)
    failing = posture_check_service.failing_counts(db, checks)
    return [PostureCheckOut(
        id=c.id, org_id=c.org_id, name=c.name, description=c.description, min_os=posture_service.min_os(c),
        disk_encryption=c.disk_encryption, antivirus=c.antivirus, firewall=c.firewall, managed=c.managed,
        location=c.location or None, network=c.network or None, processes=c.processes or {},
        rule_count=rules.get(c.id, 0), failing_devices=failing.get(c.id, 0),
    ) for c in checks]


def _taken(db: Session, org_id: int, name: str, exclude: int | None = None) -> bool:
    q = db.query(PostureCheck.id).filter(PostureCheck.org_id == org_id, PostureCheck.name == name)
    if exclude is not None:
        q = q.filter(PostureCheck.id != exclude)
    return q.first() is not None


def _budget(db: Session, org_id: int, check_id: int | None, processes: dict | None) -> None:
    try:
        posture_check_service.check_process_budget(db, org_id, check_id, processes)
    except posture_check_service.PostureCheckError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None


def _reapply(db: Session) -> None:
    """Results for every device now, then routes, hub firewall and mesh."""
    from app.services.sync_service import apply_permission_changes
    posture_service.refresh(db, apply=False)
    apply_permission_changes(db)


@router.get("", response_model=list[PostureCheckOut])
def list_checks(db: Session = Depends(get_db), _: User = Depends(require_admin),
                org: OrgScope = Depends(current_org)):
    return _out(db, scoped(db.query(PostureCheck), PostureCheck, org).order_by(PostureCheck.name).all())


class GeoIpStatus(BaseModel):
    loaded: bool
    path: str | None  # where the server looks for it; only for system accounts
    database_type: str | None
    build_date: str | None
    error: str | None


@router.get("/geoip", response_model=GeoIpStatus)
def geoip_status(user: User = Depends(require_admin)):
    """The country database location checks use (NETLOOM_GEOIP_DB_PATH): loaded, which, how old."""
    from app.services import geoip_service
    st = geoip_service.status()
    if not user.is_superadmin:
        st["path"] = None
        st["error"] = "error" if st["error"] else None
    return st


@router.post("", response_model=PostureCheckOut, status_code=status.HTTP_201_CREATED)
def create_check(body: PostureCheckCreate, db: Session = Depends(get_db), user: User = Depends(require_admin),
                 org: OrgScope = Depends(current_org)):
    org_id = org.target()
    if _taken(db, org_id, body.name):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya hay un check de postura con ese nombre")
    data = body.model_dump()
    data["min_os"] = json.dumps(data["min_os"]) if data["min_os"] else None
    data["processes"] = data["processes"] or None
    _budget(db, org_id, None, data["processes"])
    check = PostureCheck(org_id=org_id, **data)
    db.add(check)
    db.commit()
    audit_log(db, "posture_check.create", user_id=user.id, target_type="posture_check", target_id=check.id,
              changes=audit_diff({}, audit_snapshot(check, AUDIT_FIELDS)), org_id=org_id)
    posture_service.refresh(db, apply=False)  # no rule uses it yet: nothing to re-apply
    if check.processes:
        posture_check_service.notify_process_change(db, org_id)
    return _out(db, [check])[0]


@router.patch("/{check_id}", response_model=PostureCheckOut)
def update_check(check_id: int, body: PostureCheckUpdate, db: Session = Depends(get_db),
                 user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    check = get_scoped_or_404(db, PostureCheck, check_id, org, "Posture check not found")
    data = body.model_dump(exclude_unset=True)
    if data.get("name") and _taken(db, check.org_id, data["name"], exclude=check.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya hay un check de postura con ese nombre")
    if "processes" in data:
        _budget(db, check.org_id, check.id, data["processes"])
    processes_before = posture_check_service.org_processes(db, check.org_id)
    before = audit_snapshot(check, AUDIT_FIELDS)
    for key, value in data.items():
        if key == "min_os":
            check.min_os = json.dumps(value) if value else None
        elif key in ("location", "network", "processes"):
            setattr(check, key, value or None)  # null or empty: the requirement goes away
        elif value is not None or key == "description":
            setattr(check, key, value)
    db.commit()
    changes = audit_diff(before, audit_snapshot(check, AUDIT_FIELDS))
    if changes:
        audit_log(db, "posture_check.update", user_id=user.id, target_type="posture_check", target_id=check.id,
                  changes=changes, org_id=check.org_id)
    _reapply(db)
    if posture_check_service.org_processes(db, check.org_id) != processes_before:
        posture_check_service.notify_process_change(db, check.org_id)
    return _out(db, [check])[0]


@router.delete("/{check_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_check(check_id: int, force: bool = False, db: Session = Depends(get_db),
                 user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    check = get_scoped_or_404(db, PostureCheck, check_id, org, "Posture check not found")
    rules = posture_check_service.rules_using(db, check.id)
    if rules and not force:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={
            "message": "Hay reglas que piden este check de postura", "rules": rules})
    before = audit_snapshot(check, AUDIT_FIELDS)
    had_processes = bool(check.processes)
    org_id = check.org_id
    db.delete(check)  # the links to rules go with it (ON DELETE CASCADE / ORM secondary)
    db.commit()
    audit_log(db, "posture_check.delete", user_id=user.id, target_type="posture_check", target_id=check_id,
              changes={f: {"old": v, "new": None} for f, v in before.items() if v not in (None, False)},
              details={"detached_rules": rules} if rules else None, org_id=org_id)
    _reapply(db)
    if had_processes:
        posture_check_service.notify_process_change(db, org_id)
