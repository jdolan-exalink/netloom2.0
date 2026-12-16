"""Organizations (tenants): superadmins only. See docs/MULTITENANT.md."""
import re
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_superadmin
from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.user import User
from app.schemas.organization import OrganizationCreate, OrganizationResponse, OrganizationUpdate
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


def _slugify(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:63].strip("-") or "org"


def _counts(db: Session) -> tuple[dict[int, int], dict[int, int]]:
    from app.models.peer import Peer

    users = dict(db.query(User.org_id, func.count(User.id)).group_by(User.org_id).all())
    peers = dict(db.query(Peer.org_id, func.count(Peer.id)).filter(Peer.peer_type != "server")
                 .group_by(Peer.org_id).all())
    return users, peers


def _response(org: Organization, users: dict[int, int], peers: dict[int, int]) -> OrganizationResponse:
    out = OrganizationResponse.model_validate(org)
    out.user_count = users.get(org.id, 0)
    out.peer_count = peers.get(org.id, 0)
    return out


def _get(db: Session, org_id: int) -> Organization:
    org = db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return org


def _check_unique(db: Session, name: str | None, slug: str | None, exclude: int | None = None) -> None:
    for field, value in (("name", name), ("slug", slug)):
        if value is None:
            continue
        q = db.query(Organization).filter(func.lower(getattr(Organization, field)) == value.lower())
        if exclude is not None:
            q = q.filter(Organization.id != exclude)
        if q.first():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=f"Ya existe una organización con ese {'nombre' if field == 'name' else 'identificador'}")


def _domains(db: Session, value: str | None, org_id: int | None) -> str | None:
    """Normalized comma separated list (None when empty); 422 invalid, 409 owned by another org."""
    from app.services import identity

    try:
        domains = identity.parse_domains(value)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    try:
        identity.check_domains_free(db, domains, org_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return ",".join(domains) or None


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=list[OrganizationResponse])
def list_organizations(db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    users, peers = _counts(db)
    return [_response(o, users, peers) for o in db.query(Organization).order_by(Organization.id).all()]


@router.get("/{org_id}", response_model=OrganizationResponse)
def get_organization(org_id: int, db: Session = Depends(get_db), _: User = Depends(require_superadmin)):
    users, peers = _counts(db)
    return _response(_get(db, org_id), users, peers)


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
def create_organization(body: OrganizationCreate, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_superadmin)):
    from app.services.membership import ensure_all_group

    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre es obligatorio")
    slug = body.slug or _slugify(name)
    _check_unique(db, name, slug)
    domains = _domains(db, body.email_domains, None)
    org = Organization(name=name, slug=slug, description=body.description, email_domains=domains)
    db.add(org)
    db.flush()
    # Every organization starts with its own "All" group (default grant of its people/devices).
    ensure_all_group(db, org.id)
    db.commit()
    db.refresh(org)
    audit_log(db, "organization.create", user_id=admin.id, target_type="organization", target_id=org.id,
              details={"name": org.name, "slug": org.slug}, ip_address=_ip(request), org_id=org.id)
    return _response(org, {}, {})


@router.patch("/{org_id}", response_model=OrganizationResponse)
def update_organization(org_id: int, body: OrganizationUpdate, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_superadmin)):
    org = _get(db, org_id)
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
        if not changes["name"]:
            raise HTTPException(status_code=422, detail="El nombre es obligatorio")
    _check_unique(db, changes.get("name"), changes.get("slug"), exclude=org.id)
    if "email_domains" in changes:
        changes["email_domains"] = _domains(db, changes["email_domains"], org.id)
    for field, value in changes.items():
        if field in ("name", "slug") and value is None:
            continue
        setattr(org, field, value)
    db.commit()
    db.refresh(org)
    audit_log(db, "organization.update", user_id=admin.id, target_type="organization", target_id=org.id,
              details=changes, ip_address=_ip(request), org_id=org.id)
    users, peers = _counts(db)
    return _response(org, users, peers)


@router.delete("/{org_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_organization(org_id: int, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_superadmin)):
    """Only an empty organization (no users, devices or VPN networks) can be deleted.

    Its remaining configuration (groups, LANs, resources, policies, keys, logs) goes with it.
    """
    from app.models.alert import Alert
    from app.models.api_token import ApiToken
    from app.models.audit import AuditLog
    from app.models.connection_log import ConnectionLog
    from app.models.device import Device
    from app.models.dns_record import DnsRecord
    from app.models.enrollment_key import EnrollmentKey
    from app.models.flow_log import FlowLog
    from app.models.group import PeerGroup, Policy
    from app.models.ip_group import IpGroup
    from app.models.network import Network
    from app.models.overlay import Overlay
    from app.models.peer import Peer
    from app.models.router_target import RouterTarget
    from app.services.network_service import delete_network

    if org_id == DEFAULT_ORG_ID:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="La organización Default no se puede eliminar")
    org = _get(db, org_id)
    users = db.query(User).filter(User.org_id == org_id).count()
    peers = db.query(Peer).filter(Peer.org_id == org_id).count()
    overlays = db.query(Overlay).filter(Overlay.org_id == org_id).count()
    if users or peers or overlays:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"La organización todavía tiene {users} usuario(s), {peers} equipo(s) y {overlays} red(es) VPN: "
                   "eliminalos o movelos antes",
        )
    name = org.name
    from app.models.posture_check import PostureCheck
    for model in (Policy, IpGroup, PostureCheck):
        for row in db.query(model).filter(model.org_id == org_id).all():
            db.delete(row)
    db.flush()
    for group in db.query(PeerGroup).filter(PeerGroup.org_id == org_id).all():
        db.delete(group)
    db.flush()
    for network in db.query(Network).filter(Network.org_id == org_id).all():
        delete_network(db, network)
    from app.models.invitation import Invitation
    from app.models.scim import ScimGroup, ScimToken
    for group in db.query(ScimGroup).filter(ScimGroup.org_id == org_id).all():
        db.delete(group)  # its members cascade
    db.flush()
    for model in (EnrollmentKey, DnsRecord, Alert, ConnectionLog, FlowLog, AuditLog, ApiToken, Device, RouterTarget, ScimToken,
                  Invitation):
        db.query(model).filter(model.org_id == org_id).delete(synchronize_session=False)
    db.delete(org)
    db.commit()
    audit_log(db, "organization.delete", user_id=admin.id, target_type="organization", target_id=org_id,
              details={"name": name}, ip_address=_ip(request), org_id=DEFAULT_ORG_ID)
