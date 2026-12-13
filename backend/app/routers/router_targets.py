"""Branch routers (MikroTik / OPNsense) managed over SSH, and the sync overview."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404, scoped
from app.models.peer import Peer
from app.models.router_target import RouterTarget
from app.models.user import User
from app.schemas.router_target import RouterTargetCreate, RouterTargetUpdate
from app.services import sync_overview
from app.services.audit_service import log as audit_log
from app.services.routers import service
from app.utils.secret_box import encrypt

router = APIRouter(prefix="/api/routers", tags=["routers"])
sync_router = APIRouter(prefix="/api/sync", tags=["sync"])


def _get(db: Session, router_id: int, org: OrgScope | None = None) -> RouterTarget:
    return get_scoped_or_404(db, RouterTarget, router_id, org, "Router no encontrado")


@router.get("")
def list_routers(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return [sync_overview.router_dict(t) for t in scoped(db.query(RouterTarget), RouterTarget, org).all()]


@router.post("", status_code=201)
def create_router(body: RouterTargetCreate, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    peer = get_scoped_or_404(db, Peer, body.peer_id, org, "Sitio no encontrado (sólo los sitios pueden gestionarse por SSH)")
    if peer.peer_type != "branch_office":
        raise HTTPException(404, "Sitio no encontrado (sólo los sitios pueden gestionarse por SSH)")
    if db.query(RouterTarget).filter(RouterTarget.peer_id == peer.id).first():
        raise HTTPException(409, "Este sitio ya tiene un router asociado")
    data = body.model_dump(exclude={"secret"})
    target = RouterTarget(**data, secret_encrypted=encrypt(body.secret), org_id=peer.org_id)
    db.add(target)
    db.commit()
    db.refresh(target)
    audit_log(db, "router.created", user_id=user.id, target_type="peer", target_id=peer.id,
              details={"vendor": target.vendor, "host": target.host})
    return sync_overview.router_dict(target)


@router.put("/{router_id}")
def update_router(router_id: int, body: RouterTargetUpdate, db: Session = Depends(get_db),
                  user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    target = _get(db, router_id, org)
    if (body.host, body.port) != (target.host, target.port):
        target.host_key_fingerprint = None  # another machine: pin its key again
    for key, value in body.model_dump(exclude={"secret"}).items():
        setattr(target, key, value)
    if body.secret:
        target.secret_encrypted = encrypt(body.secret)
    db.commit()
    audit_log(db, "router.updated", user_id=user.id, target_type="peer", target_id=target.peer_id,
              details={"vendor": target.vendor, "host": target.host, "secret_changed": bool(body.secret)})
    return sync_overview.router_dict(target)


@router.delete("/{router_id}", status_code=204)
def delete_router(router_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    """Stops managing the router. Nothing is removed from the router itself."""
    target = _get(db, router_id, org)
    audit_log(db, "router.deleted", user_id=user.id, target_type="peer", target_id=target.peer_id,
              details={"host": target.host})
    db.delete(target)
    db.commit()


@router.post("/{router_id}/forget-host-key")
def forget_host_key(router_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    target = _get(db, router_id, org)
    old = target.host_key_fingerprint
    target.host_key_fingerprint = None
    if target.last_status == "host_key_mismatch":
        target.last_status = "never" if target.applied_revision is None else "drift"
    db.commit()
    audit_log(db, "router.host_key_forgotten", user_id=user.id, target_type="peer", target_id=target.peer_id,
              details={"fingerprint": old})
    return sync_overview.router_dict(target)


@router.post("/{router_id}/test")
def test_router(router_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return service.test_connection(db, _get(db, router_id, org))


@router.post("/{router_id}/check")
def check_router(router_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return service.check(db, _get(db, router_id, org))


@router.get("/{router_id}/preview")
def preview_router(router_id: int, mode: str = "sync", db: Session = Depends(get_db),
                   _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    if mode not in ("sync", "deploy"):
        raise HTTPException(422, "mode debe ser sync o deploy")
    return service.preview(db, _get(db, router_id, org), create=mode == "deploy")


@router.post("/{router_id}/deploy")
def deploy_router(router_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return service.sync(db, _get(db, router_id, org), create=True, user_id=user.id)


@router.post("/{router_id}/sync")
def sync_router_now(router_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return service.sync(db, _get(db, router_id, org), create=False, user_id=user.id)


@sync_router.get("/overview")
def overview(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return sync_overview.build(db, org)


@sync_router.post("/routers")
def sync_all_routers(db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    """Sync every router that is behind the current revision (deployed ones only)."""
    results = service.sync_outdated(db, only_auto=False, user_id=user.id, scope=org)
    return {"results": results, "synced": sum(1 for r in results if r["ok"]), "total": len(results)}
