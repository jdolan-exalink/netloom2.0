import ipaddress

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, scoped
from app.models.user import User
from app.schemas.access import AccessChanges, AccessCheckRequest, AccessCheckResult, AccessMatrix
from app.services import access_service

router = APIRouter(prefix="/api/access", tags=["access"])


@router.get("/matrix", response_model=AccessMatrix)
def get_matrix(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return access_service.get_matrix(db, org.org_id)


@router.post("/changes", response_model=AccessMatrix)
def apply_changes(body: AccessChanges, db: Session = Depends(get_db), user: User = Depends(require_admin),
                  org: OrgScope = Depends(current_org)):
    try:
        return access_service.apply_changes(db, body.changes, user_id=user.id, org_id=org.org_id)
    except access_service.AccessError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/check", response_model=AccessCheckResult)
def check_access(body: AccessCheckRequest, db: Session = Depends(get_db), _: User = Depends(require_admin),
                 org: OrgScope = Depends(current_org)):
    from app.schemas.ip_group import normalize_domain

    domain = None
    try:
        ipaddress.ip_address(body.ip.strip())
    except ValueError:
        try:
            domain = normalize_domain(body.ip)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Invalid IP address or domain") from e
    try:
        if domain is not None:
            return access_service.check_domain(db, body.peer_id, domain, org_id=org.org_id)
        return access_service.check(db, body.peer_id, body.ip.strip(), org_id=org.org_id)
    except access_service.AccessError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e


@router.get("/enforcement")
def enforcement(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    """Where the rules are enforced: the hub always (when on), and mesh agents that filter locally."""
    from datetime import datetime, timezone

    from app.models.peer import Peer
    from app.models.server_config import ServerConfig
    from app.services.mesh_service import CANDIDATE_TTL, _utc

    cfg = db.query(ServerConfig).first()
    now = datetime.now(timezone.utc)
    active = [
        p for p in scoped(db.query(Peer).filter(Peer.is_enabled == True, Peer.mesh_reported_at.isnot(None)), Peer, org).all()  # noqa: E712
        if (_utc(p.mesh_reported_at) and now - _utc(p.mesh_reported_at) <= CANDIDATE_TTL)
    ]
    return {
        "firewall_enabled": bool(cfg and cfg.firewall_enabled),
        "mesh_enabled": bool(cfg and cfg.mesh_enabled),
        "mesh_agents": len(active),
        "filtering_agents": sum(1 for p in active if p.mesh_firewall),
    }
