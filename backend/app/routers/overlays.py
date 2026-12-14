"""Multi-network: extra WireGuard overlays (wg1, wg2, ...). Writes are admin-only (rbac)."""
import ipaddress

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.services.tenancy import OrgScope, get_scoped_or_404
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.overlay import DefaultOverlay, OverlayCreate, OverlayList, OverlayResponse, OverlayUpdate
from app.services import overlay_service, wg_service
from app.services.audit_service import diff as audit_diff, log as audit_log, snapshot as audit_snapshot
from app.services.overlay_service import OverlayConflict, OverlayError
from app.services.peer_service import _bump_config_changed

router = APIRouter(prefix="/api/overlays", tags=["overlays"])

AUDIT_FIELDS = ("name", "interface_name", "subnet", "listen_port", "mtu", "dns", "endpoint",
                "enabled", "isolated", "description")


def _endpoint(db: Session) -> str:
    cfg = db.query(ServerConfig).first()
    return cfg.endpoint if cfg else ""


def _response(db: Session, overlay, counts: dict | None = None) -> OverlayResponse:
    count = (counts or {}).get(overlay.id) if counts is not None else overlay_service.peer_count(db, overlay.id)
    return OverlayResponse.build(overlay, peer_count=count or 0, default_endpoint=_endpoint(db))


def _get(db: Session, overlay_id: int, org: OrgScope | None = None):
    from app.models.overlay import Overlay

    return get_scoped_or_404(db, Overlay, overlay_id, org, "Red VPN no encontrada")


def _errors(exc: Exception) -> HTTPException:
    if isinstance(exc, OverlayConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _apply(db: Session) -> None:
    """Peers of the overlay get a new revision; the hub regenerates every interface.

    ApplyError (saved, not applied) becomes a 503 through the app's handler.
    """
    _bump_config_changed(db)
    db.commit()
    try:
        wg_service.apply_config(db)
    finally:
        from app import dns
        dns.start_from_db()  # one hub DNS listener per enabled overlay (no-op outside the server)


@router.get("", response_model=OverlayList)
def list_overlays(db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    counts = overlay_service.counts_by_overlay(db, org)
    cfg = db.query(ServerConfig).first()
    default = None
    if cfg:
        default = DefaultOverlay(
            name="default", interface_name=cfg.interface_name or "wg0",
            subnet=str(ipaddress.ip_network(cfg.address, strict=False)), address=cfg.address,
            listen_port=cfg.listen_port, endpoint=cfg.endpoint, peer_count=counts.get(None, 0),
        )
    return OverlayList(
        default=default,
        overlays=[_response(db, o, counts) for o in overlay_service.list_overlays(db, org)],
        suggested_interface=overlay_service.suggest_interface(db),
        suggested_port=overlay_service.suggest_port(db),
    )


@router.get("/{overlay_id}", response_model=OverlayResponse)
def get_overlay(overlay_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    overlay = _get(db, overlay_id, org)
    response = _response(db, overlay)
    response.is_up = overlay_service.interface_up(overlay.interface_name)
    return response


@router.post("", response_model=OverlayResponse, status_code=status.HTTP_201_CREATED)
def create_overlay(body: OverlayCreate, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    from app.models.organization import Organization

    target_org = org.target(body.org_id)
    if db.get(Organization, target_org) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    try:
        overlay = overlay_service.create_overlay(db, body, org_id=target_org)
    except (OverlayError, OverlayConflict) as exc:
        raise _errors(exc)
    audit_log(db, "overlay.create", user_id=user.id, target_type="overlay", target_id=overlay.id,
              details=audit_snapshot(overlay, AUDIT_FIELDS))
    _apply(db)
    return _response(db, overlay)


@router.patch("/{overlay_id}", response_model=OverlayResponse)
def update_overlay(overlay_id: int, body: OverlayUpdate, db: Session = Depends(get_db),
                   user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    overlay = _get(db, overlay_id, org)
    before = audit_snapshot(overlay, AUDIT_FIELDS)
    try:
        overlay = overlay_service.update_overlay(db, overlay, body)
    except (OverlayError, OverlayConflict) as exc:
        db.rollback()
        raise _errors(exc)
    changes = audit_diff(before, audit_snapshot(overlay, AUDIT_FIELDS))
    if changes:
        audit_log(db, "overlay.update", user_id=user.id, target_type="overlay", target_id=overlay.id,
                  details={"name": overlay.name}, changes=changes)
        _apply(db)
    return _response(db, overlay)


def _toggle(db: Session, overlay_id: int, enabled: bool, user: User, org: OrgScope | None = None) -> OverlayResponse:
    overlay = _get(db, overlay_id, org)
    if overlay.enabled != enabled:
        overlay.enabled = enabled
        db.commit()
        audit_log(db, "overlay.enable" if enabled else "overlay.disable", user_id=user.id,
                  target_type="overlay", target_id=overlay.id, details={"name": overlay.name})
        _apply(db)
    return _response(db, overlay)


@router.post("/{overlay_id}/enable", response_model=OverlayResponse)
def enable_overlay(overlay_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return _toggle(db, overlay_id, True, user, org)


@router.post("/{overlay_id}/disable", response_model=OverlayResponse)
def disable_overlay(overlay_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    return _toggle(db, overlay_id, False, user, org)


@router.delete("/{overlay_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_overlay(overlay_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    overlay = _get(db, overlay_id, org)
    name = overlay.name
    try:
        iface = overlay_service.delete_overlay(db, overlay)
    except OverlayConflict as exc:
        raise _errors(exc)
    audit_log(db, "overlay.delete", user_id=user.id, target_type="overlay", target_id=overlay_id,
              details={"name": name, "interface_name": iface})
    overlay_service.remove_interface(iface)
    _apply(db)
