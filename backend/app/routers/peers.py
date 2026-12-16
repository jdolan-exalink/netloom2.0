from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
import hashlib
import json
import re
from typing import Literal

from app.database import get_db
from app.dependencies import current_org, require_admin, require_superadmin
from app.schemas.organization import MoveOrgRequest
from app.services.tenancy import OrgScope
from app.models.network import Network
from app.models.user import User
from app.schemas.peer import (
    BranchOfficeCreate,
    PeerOverrideCreate,
    PeerPermissionSummary,
    PeerResponse,
    PeerUpdate,
    ConfigAppliedRequest,
    RoadWarriorCreate,
)
from app.schemas.group import AddMembersRequest
from app.schemas.peer_metrics import PeerMetricsResponse
from app.services import peer_service
from app.services.audit_service import diff as audit_diff, log as audit_log, snapshot as audit_snapshot
from app.services.config_service import generate_client_config, generate_mikrotik_config, generate_mikrotik_manual_commands
from app.services.policy_compiler import compile_allowed_cidrs, compile_client_allowed_ips, compile_override_summary
from app.utils.qr import generate_qr_png

router = APIRouter(prefix="/api/peers", tags=["peers"])

PEER_AUDIT_FIELDS = ("name", "description", "device_type", "network_id", "dns", "persistent_keepalive",
                     "tunnel_mode", "remote_subnets", "user_id", "is_enabled", "overlay_id", "assigned_ip")


def _get_server_config(db, peer=None):
    """server_config, or the hub side of the peer's overlay (its own key, endpoint and port)."""
    from app.models.server_config import ServerConfig
    from app.services.overlay_service import server_view
    cfg = db.query(ServerConfig).first()
    if not cfg:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server config not initialised yet",
        )
    return server_view(db, peer, cfg) if peer is not None else cfg


@router.get("", response_model=list[PeerResponse])
def list_peers(
    peer_type: str | None = None,
    db: Session = Depends(get_db),
    viewer: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    from app.services.wg_service import get_peer_statuses

    peers = peer_service.list_peers(db, peer_type=peer_type, scope=org)
    wg_statuses = get_peer_statuses()
    from app.services.posture_check_service import checks_by_org
    by_org = checks_by_org(db)  # once, not once per device
    from app.services.peer_metrics_service import totals_24h
    traffic = totals_24h(db, [p.id for p in peers])  # one grouped query over the hourly rollups

    result = []
    for p in peers:
        wg = wg_statuses.get(p.public_key)
        row = PeerResponse.from_orm_peer(p, db=db, wg_status=wg, posture_checks=by_org)
        row.rx_24h, row.tx_24h = traffic.get(p.id, (0, 0))
        result.append(_for_viewer(row, viewer))
    return result


def _for_viewer(row: PeerResponse, viewer: User) -> PeerResponse:
    """MDM/EDR integrations are global (docs/MDM-EDR.md): an organization's admins see the
    verdict, not the integration's name or detail, which may belong to another organization."""
    if row.posture_mdm and not getattr(viewer, "is_superadmin", False):
        row.posture_mdm = [{"integration": "MDM/EDR", "integration_id": None, "provider": None,
                            "compliant": v["compliant"], "detail": None, "matched_by": v["matched_by"],
                            "seen_at": v["seen_at"]} for v in row.posture_mdm]
    return row


@router.get("/{peer_id}", response_model=PeerResponse)
def get_peer(
    peer_id: int,
    db: Session = Depends(get_db),
    viewer: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    from app.services.wg_service import get_peer_statuses

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")

    wg_statuses = get_peer_statuses()
    wg = wg_statuses.get(peer.public_key)

    return _for_viewer(PeerResponse.from_orm_peer(peer, db=db, wg_status=wg), viewer)


@router.get("/{peer_id}/metrics", response_model=PeerMetricsResponse)
def get_peer_metrics(
    peer_id: int,
    range: Literal["1h", "24h", "7d", "30d"] = "24h",
    tz: str = Query(default="UTC", max_length=64, description="IANA time zone for day and 6 h buckets"),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Traffic and connection history of one device (raw samples up to 24 h, hourly rollups beyond)."""
    from app.services import peer_metrics_service
    from app.services.wg_service import get_peer_statuses

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    data = peer_metrics_service.series(db, peer, range, tz=tz)
    wg = get_peer_statuses().get(peer.public_key)
    data["last_handshake"] = int(wg.last_handshake or 0) if wg else 0
    return data


@router.post("/roadwarrior", response_model=PeerResponse, status_code=status.HTTP_201_CREATED)
def create_roadwarrior(
    body: RoadWarriorCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    if body.username and not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo un administrador puede crear o vincular usuarios",
        )
    try:
        peer = peer_service.create_roadwarrior(db, body, created_by=current_user.id, org_id=org.org_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    audit_log(db, "peer.create", user_id=current_user.id, target_type="peer", target_id=peer.id,
              details={"name": peer.name, "type": "roadwarrior", "owner": peer.user.username if peer.user else None})
    return PeerResponse.from_orm_peer(peer, db=db)


@router.post("/branch-office", response_model=PeerResponse, status_code=status.HTTP_201_CREATED)
def create_branch_office(
    body: BranchOfficeCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    try:
        peer = peer_service.create_branch_office(db, body, created_by=current_user.id, org_id=org.target())
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    audit_log(db, "peer.create", user_id=current_user.id, target_type="peer", target_id=peer.id, details={"name": peer.name, "type": "branch_office"})
    return PeerResponse.from_orm_peer(peer, db=db)


@router.patch("/{peer_id}", response_model=PeerResponse)
def update_peer(
    peer_id: int,
    body: PeerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    if body.username and not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo un administrador puede crear o vincular usuarios",
        )
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    before = audit_snapshot(peer, PEER_AUDIT_FIELDS)
    try:
        peer = peer_service.update_peer(db, peer, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    changes = audit_diff(before, audit_snapshot(peer, PEER_AUDIT_FIELDS))
    if changes:
        audit_log(db, "peer.update", user_id=current_user.id, target_type="peer", target_id=peer.id,
                  details={"name": peer.name}, changes=changes)
    return PeerResponse.from_orm_peer(peer, db=db)


@router.post("/{peer_id}/groups", response_model=PeerResponse)
def update_peer_groups(
    peer_id: int,
    body: AddMembersRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Replace all group memberships for a peer with the given list."""
    from app.models.group import PeerGroupMember
    from app.services.peer_service import _bump_config_changed
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")

    from app.models.group import PeerGroup
    from app.services.tenancy import require_org_refs
    require_org_refs(db, PeerGroup, body.peer_ids, peer.org_id, "Group not found")
    db.query(PeerGroupMember).filter(PeerGroupMember.peer_id == peer_id).delete()

    for gid in body.peer_ids:
        db.add(PeerGroupMember(peer_id=peer_id, group_id=gid))

    _bump_config_changed(db)
    db.commit()
    db.refresh(peer)
    from app.services import wg_service
    wg_service.apply_config(db)
    return PeerResponse.from_orm_peer(peer, db=db)


def _protect_system_peer(peer):
    if getattr(peer, 'is_system', False):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot modify the system peer")


def _opnsense_nat_sources(db: Session, peer) -> list[str]:
    """LANs of a site its router has to masquerade into the tunnel (router mode only)."""
    subnets: set[str] = set()
    networks = db.query(Network).filter(Network.peer_id == peer.id, Network.network_type == "lan").all()
    subnets.update(n.subnet for n in networks if n.nat_enabled)
    if peer.remote_subnets:
        try:
            subnets.update(json.loads(peer.remote_subnets))
        except (TypeError, ValueError):
            pass
    return sorted(subnets)


@router.delete("/{peer_id}")
def revoke_peer(
    peer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    peer_org = peer.org_id
    try:
        peer_service.revoke_peer(db, peer)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to revoke peer: {str(e)}")
    audit_log(db, "peer.revoke", user_id=current_user.id, target_type="peer", target_id=peer_id, details={"name": peer.name},
              org_id=peer_org)
    return {"message": f"Peer '{peer.name}' deleted successfully"}


@router.post("/{peer_id}/toggle", response_model=PeerResponse)
def toggle_peer(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    try:
        peer = peer_service.toggle_peer(db, peer)
    except peer_service.PendingApproval as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return PeerResponse.from_orm_peer(peer, db=db)


def _pending_action(peer_id: int, db: Session, user: User, org: OrgScope, action) -> PeerResponse | dict:
    from app.services import approval_service

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    try:
        peer = action(db, peer, user.id)
    except approval_service.ApprovalConflict as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if peer is None:  # a rejected new device is deleted
        return {"deleted": True}
    return PeerResponse.from_orm_peer(peer, db=db)


@router.post("/{peer_id}/approve", response_model=PeerResponse)
def approve_peer(
    peer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """A new device, or a device's new key from another computer, gets access (device approval)."""
    from app.services import approval_service
    return _pending_action(peer_id, db, user, org, approval_service.approve)


@router.post("/{peer_id}/reject", response_model=None)
def reject_peer(
    peer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Drop the pending request: a new key is discarded (returns the device), a new device is
    deleted (returns ``{"deleted": true}``)."""
    from app.services import approval_service
    return _pending_action(peer_id, db, user, org, approval_service.reject)


class PostureExempt(BaseModel):
    exempt: bool


@router.put("/{peer_id}/posture-exempt", response_model=PeerResponse)
def set_posture_exempt(
    peer_id: int,
    body: PostureExempt,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Leave this device out of the posture requirements (or put it back)."""
    from app.services import posture_service
    from app.services.audit_service import log as audit_log

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    if peer.posture_exempt != body.exempt:
        peer.posture_exempt = body.exempt
        db.commit()
        audit_log(db, "device.posture_exempt", user_id=user.id, target_type="peer", target_id=peer.id,
                  details={"exempt": body.exempt})
        posture_service.apply_changes(db)
    db.refresh(peer)
    return PeerResponse.from_orm_peer(peer, db=db)


class SessionExpiryExempt(BaseModel):
    exempt: bool


@router.put("/{peer_id}/session-expiry-exempt", response_model=PeerResponse)
def set_session_expiry_exempt(
    peer_id: int,
    body: SessionExpiryExempt,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Leave this device out of session expiry (or put it back): e.g. a device without the app."""
    from app.services import session_expiry_service

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    if peer.session_expiry_exempt != body.exempt:
        peer.session_expiry_exempt = body.exempt
        db.commit()
        audit_log(db, "device.session_expiry_exempt", user_id=user.id, target_type="peer", target_id=peer.id,
                  details={"exempt": body.exempt})
        session_expiry_service.refresh(db, [peer])  # exempt: access back at once; not: the clock decides
    db.refresh(peer)
    return PeerResponse.from_orm_peer(peer, db=db)


@router.post("/{peer_id}/require-login", response_model=PeerResponse)
def require_login(
    peer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Expire the device's session now: no access until its person signs in again."""
    from app.models.server_config import ServerConfig
    from app.services import session_expiry_service

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    if not session_expiry_service.enabled(db.query(ServerConfig).first()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="El vencimiento de sesión está apagado (Acceso → Postura)")
    if not session_expiry_service.applies(peer):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Este equipo no vence: no es de una persona o está exento")
    session_expiry_service.require_login(db, peer)
    audit_log(db, "device.session_login_required", user_id=user.id, target_type="peer", target_id=peer.id)
    db.refresh(peer)
    return PeerResponse.from_orm_peer(peer, db=db)


@router.post("/{peer_id}/regenerate-keys", response_model=PeerResponse)
def regenerate_keys(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _protect_system_peer(peer)
    try:
        peer = peer_service.regenerate_keys(db, peer)
    except peer_service.ClientManagedKey as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return PeerResponse.from_orm_peer(peer, db=db)


def _require_server_key(peer) -> None:
    """A full config needs the private key; client-managed devices never gave it to us."""
    if peer.key_source == "client":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=peer_service.CLIENT_KEY_MESSAGE)


@router.get("/{peer_id}/config")
def download_config(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _require_server_key(peer)
    _protect_system_peer(peer)
    server_cfg = _get_server_config(db, peer)
    allowed_cidrs = compile_client_allowed_ips(db, peer_id)
    config_str = generate_client_config(peer, server_cfg, allowed_cidrs)
    
    from datetime import datetime, timezone
    peer.last_config_hash = hashlib.sha256(config_str.encode()).hexdigest()
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()
    
    filename = f"{peer.name.lower().replace(' ', '-')}.conf"
    return Response(
        content=config_str,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{peer_id}/config/mikrotik")
def download_mikrotik_config(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Download MikroTik RouterOS CLI commands for WinBox terminal."""
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _require_server_key(peer)
    _protect_system_peer(peer)
    server_cfg = _get_server_config(db, peer)
    allowed_cidrs = compile_client_allowed_ips(db, peer_id)
    
    config_str = generate_mikrotik_manual_commands(peer, server_cfg, allowed_cidrs)
    from datetime import datetime, timezone
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()
    
    filename = f"{peer.name.lower().replace(' ', '-')}-mikrotik.txt"
    return Response(
        content=config_str,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{peer_id}/config/opnsense")
def download_opnsense_config(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Shell script for the router: a site runs it as a router, a client as a roadwarrior."""
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _require_server_key(peer)
    _protect_system_peer(peer)

    from app.models.router_target import RouterTarget
    from app.services.routers import service as router_service
    from app.services.routers.opnsense import build_script, build_shell_command
    from app.services.routers.ssh_transport import RouterError

    # Same interface name the SSH flow would use, so both never create two tunnels.
    target = db.query(RouterTarget).filter(RouterTarget.peer_id == peer.id).first()
    interface = target.interface_name if target else f"netloom-{peer.id}"
    mode = "router" if peer.peer_type == "branch_office" else "roadwarrior"
    try:
        desired = router_service.desired_for_peer(db, peer, interface)
    except RouterError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    script = build_script(
        desired, "apply", create=True, mode=mode,
        nat_sources=_opnsense_nat_sources(db, peer) if mode == "router" else [],
    )

    from datetime import datetime, timezone
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()

    label = " ".join(peer.name.split())
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-").lower() or "site"
    return Response(
        content=build_shell_command(script, label),
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{slug}-opnsense.sh"'},
    )


@router.get("/{peer_id}/qrcode")
def get_qrcode(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    _require_server_key(peer)
    _protect_system_peer(peer)
    server_cfg = _get_server_config(db, peer)
    allowed_cidrs = compile_client_allowed_ips(db, peer_id)
    config_str = generate_client_config(peer, server_cfg, allowed_cidrs)
    from datetime import datetime, timezone
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()
    png_bytes = generate_qr_png(config_str)
    return Response(content=png_bytes, media_type="image/png")


@router.get("/{peer_id}/permissions", response_model=PeerPermissionSummary)
def get_permissions(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    return compile_override_summary(db, peer_id)


@router.post("/{peer_id}/overrides")
def upsert_override(
    peer_id: int,
    body: PeerOverrideCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    return peer_service.upsert_override(db, peer, body)


@router.delete("/{peer_id}/overrides/{network_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_override(
    peer_id: int,
    network_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    if not peer_service.get_peer(db, peer_id, org):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Override not found")
    deleted = peer_service.delete_override(db, peer_id, network_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Override not found")


@router.get("/{peer_id}/sync-status")
def get_sync_status(
    peer_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """
    Return sync status for a peer.
    - green: config matches (the client confirmed the current revision)
    - yellow: pending — never downloaded, outdated, or awaiting confirmation
    - red: reserved for real synchronization errors
    """
    from app.models.server_config import ServerConfig
    from app.services.wg_service import get_peer_statuses

    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")

    server_cfg = db.query(ServerConfig).first()
    config_changed_at = server_cfg.last_config_changed_at if server_cfg else None

    from app.services.sync_service import sync_state
    sync_status, message = sync_state(peer)

    wg_statuses = get_peer_statuses()
    wg = wg_statuses.get(peer.public_key)
    is_online = wg.is_online if wg else False

    return {
        "peer_id": peer.id,
        "peer_name": peer.name,
        "sync_status": sync_status,
        "sync_message": message,
        "is_online": is_online,
        "last_config_downloaded_at": peer.last_config_downloaded_at.isoformat() if peer.last_config_downloaded_at else None,
        "last_config_changed_at": config_changed_at.isoformat() if config_changed_at else None,
        "config_revision": peer.config_revision,
        "applied_config_revision": peer.applied_config_revision,
        "last_config_applied_at": peer.last_config_applied_at.isoformat() if peer.last_config_applied_at else None,
    }


@router.post("/{peer_id}/config/ack")
def acknowledge_manual_config(peer_id: int, body: ConfigAppliedRequest, db: Session = Depends(get_db), user: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    """Explicit operator confirmation for routers without a managed sync client."""
    from datetime import datetime, timezone
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer or peer.is_system:
        raise HTTPException(404, "Peer no encontrado")
    if body.revision != peer.config_revision or body.revision <= 0:
        raise HTTPException(409, "La configuración cambió; descargá y aplicá la revisión actual")
    peer.applied_config_revision = body.revision
    peer.last_config_applied_at = datetime.now(timezone.utc)
    db.commit()
    audit_log(db, "peer.config_applied_manual", user_id=user.id, target_type="peer", target_id=peer.id,
              details={"revision": body.revision})
    return {"applied_revision": body.revision}


@router.get("/{peer_id}/config/update-mikrotik")
def mikrotik_update(peer_id: int, interface: str, db: Session = Depends(get_db), _: User = Depends(require_admin), org: OrgScope = Depends(current_org)):
    import re
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", interface):
        raise HTTPException(422, "Nombre de interfaz inválido")
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer or peer.peer_type != "branch_office":
        raise HTTPException(404, "Sucursal no encontrada")
    cfg = _get_server_config(db, peer)
    routes = compile_client_allowed_ips(db, peer_id)
    marker = f"netloom-{peer_id}"
    lines = [f'/interface wireguard peers set [find interface={interface} public-key="{cfg.public_key}"] allowed-address={",".join(routes)}',
             f'/ip route remove [find comment="{marker}"]']
    lines.extend(f'/ip route add dst-address={cidr} gateway={interface} comment="{marker}"' for cidr in routes)
    from datetime import datetime, timezone
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()
    return Response("\n".join(lines) + "\n", media_type="text/plain")


@router.post("/{peer_id}/move-org", response_model=PeerResponse)
def move_peer_to_org(
    peer_id: int,
    body: MoveOrgRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_superadmin),
    org: OrgScope = Depends(current_org),
):
    """Superadmins (role admin): move a device to another organization (docs/MULTITENANT.md)."""
    from app.services import org_move

    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu rol no permite hacer este cambio")
    peer = peer_service.get_peer(db, peer_id, org)
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    try:
        result = org_move.move_peer(db, peer, body.org_id)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except org_move.MoveConflict as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    audit_log(db, "peer.move_org", user_id=current_user.id, target_type="peer", target_id=peer.id,
              details={"name": peer.name, **result}, changes={"org_id": {"old": result["from_org_id"], "new": body.org_id}},
              ip_address=request.client.host if request.client else None, org_id=body.org_id)
    db.refresh(peer)
    return PeerResponse.from_orm_peer(peer, db=db)
