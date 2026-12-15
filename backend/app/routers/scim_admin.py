"""Panel side of SCIM: tokens and the link of each pushed group to a NetLoom group.
Under /api/system, so superadmin only (app/services/rbac.py)."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_admin
from app.models.group import PeerGroup
from app.models.organization import Organization
from app.models.scim import ScimGroup, ScimGroupMember, ScimToken
from app.models.user import User
from app.services import scim_service
from app.services.audit_service import log as audit_log

router = APIRouter(prefix="/api/system/scim", tags=["scim-admin"])


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    org_id: int = 1


class TokenOut(BaseModel):
    id: int
    name: str
    org_id: int
    org_name: str | None = None
    prefix: str
    created_at: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class GroupLink(BaseModel):
    peer_group_id: int | None


def _out(db: Session, t: ScimToken) -> TokenOut:
    org = db.get(Organization, t.org_id)
    return TokenOut(id=t.id, name=t.name, org_id=t.org_id, org_name=org.name if org else None, prefix=t.prefix,
                    created_at=t.created_at, last_used_at=t.last_used_at, revoked_at=t.revoked_at)


@router.get("/tokens", response_model=list[TokenOut])
def list_tokens(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return [_out(db, t) for t in db.query(ScimToken).order_by(ScimToken.id.desc()).all()]


@router.post("/tokens", status_code=201)
def create_token(body: TokenCreate, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    if db.get(Organization, body.org_id) is None:
        raise HTTPException(422, "Organización inexistente")
    t, raw = scim_service.create_token(db, body.org_id, body.name.strip())
    audit_log(db, "scim.token.create", user_id=admin.id, details={"name": t.name, "org_id": t.org_id})
    return {**_out(db, t).model_dump(mode="json"), "token": raw}


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    t = db.get(ScimToken, token_id)
    if t is None:
        raise HTTPException(404, "Token no encontrado")
    scim_service.revoke_token(db, t)
    audit_log(db, "scim.token.revoke", user_id=admin.id, details={"name": t.name, "org_id": t.org_id})
    return Response(status_code=204)


@router.get("/groups")
def list_groups(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    """Every organization's pushed groups, each with the NetLoom groups of its own organization to
    link to (/api/groups is scoped to the active organization, so the panel cannot ask it)."""
    counts = dict(db.query(ScimGroupMember.scim_group_id, func.count()).group_by(ScimGroupMember.scim_group_id).all())
    orgs = {o.id: o.name for o in db.query(Organization).all()}
    options: dict[int, list[dict]] = {}
    for pg in db.query(PeerGroup).order_by(func.lower(PeerGroup.name)).all():
        options.setdefault(pg.org_id, []).append({"id": pg.id, "name": pg.name})
    return [{"id": g.id, "org_id": g.org_id, "org_name": orgs.get(g.org_id), "display_name": g.display_name,
             "peer_group_id": g.peer_group_id, "members": counts.get(g.id, 0), "options": options.get(g.org_id, [])}
            for g in db.query(ScimGroup).order_by(ScimGroup.org_id, func.lower(ScimGroup.display_name)).all()]


@router.patch("/groups/{gid}")
def link_group(gid: str, body: GroupLink, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    g = db.get(ScimGroup, gid)
    if g is None:
        raise HTTPException(404, "Grupo no encontrado")
    if body.peer_group_id is not None:
        pg = db.get(PeerGroup, body.peer_group_id)
        if pg is None or pg.org_id != g.org_id:
            raise HTTPException(422, "El grupo de NetLoom tiene que ser de la misma organización")
    scim_service.link_group(db, g, body.peer_group_id, actor=admin.id)
    return {"id": g.id, "peer_group_id": g.peer_group_id}
