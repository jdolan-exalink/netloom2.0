from datetime import datetime, timezone
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.dependencies import current_org, get_current_user, require_admin, require_superadmin
from app.schemas.organization import MoveOrgRequest
from app.services.tenancy import OrgScope, scoped
from app.models.user import User
from app.models.user_group import UserGroup
from app.models.group import PeerGroup
from app.schemas.user import (
    UserCreateRequest,
    UserUpdateRequest,
    UserChangePasswordRequest,
    UserResetPasswordRequest,
    UserResponse,
    UserDetailResponse,
    GroupSummary,
    UserGroupAssignRequest,
    UserNetworkAssignment,
    UserNetworkAssignmentCreate,
    MessageResponse,
)
from app.services.auth_service import hash_password, revoke_all_user_tokens, verify_password
from app.services.audit_service import diff as audit_diff, log as audit_log, snapshot as audit_snapshot
from app.services import iptables_service
from app.services.membership import grant_default_all_group
from app.models.user import UserNetworkAccess
from app.models.network import Network
from app.models.peer import Peer
from app.services import wg_service

router = APIRouter(prefix="/api/v1/users", tags=["users-v1"])

logger = logging.getLogger(__name__)


def _target(db: Session, user_id: int, org: OrgScope, current_user: User | None = None) -> User:
    """A user of the request's organization (404 otherwise). Only superadmins may change superadmins."""
    user = scoped(db.query(User), User, org).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if current_user is not None and user.is_superadmin and not current_user.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Sólo un superadministrador puede modificar esta cuenta")
    return user


def _set_owned_peers_enabled(db: Session, user_id: int, enabled: bool) -> int:
    """Take a user's devices offline with the account, or bring back only those.

    Disabling marks each device it switches off; enabling turns back on only the
    marked ones, so devices an admin disabled or revoked on purpose stay off.
    """
    peers = db.query(Peer).filter(Peer.user_id == user_id).all()
    changed = 0
    for peer in peers:
        if enabled:
            if not peer.disabled_with_owner:
                continue
            peer.disabled_with_owner = False
            if peer.revoked_at is None:
                peer.is_enabled = True
        else:
            if not peer.is_enabled:
                continue
            peer.is_enabled = False
            peer.disabled_with_owner = True
        changed += 1
    if not changed:
        return 0

    db.commit()
    try:
        wg_service.apply_config(db)
    except Exception:  # keep the account change even if the tunnel apply fails
        logger.exception("No se pudo aplicar la configuración de WireGuard tras cambiar el estado del usuario")
    return changed


@router.get("", response_model=list[UserDetailResponse])
def list_users(
    search: Optional[str] = Query(None, description="Search by username or email"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    is_admin: Optional[bool] = Query(None, description="Filter by admin status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """List users (with their groups) with optional filtering and search.

    Machine identities created by enrollment keys are not people: they show up as devices.
    """
    query = scoped(db.query(User), User, org).filter(User.auth_source != "machine")
    
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            (User.username.ilike(search_pattern)) |
            (User.email.ilike(search_pattern) if User.email is not None else False)
        )
    
    if is_active is not None:
        query = query.filter(User.is_active == is_active)
    
    if is_admin is not None:
        query = query.filter(User.is_admin == is_admin)
    
    users = query.order_by(User.id).offset(skip).limit(limit).all()

    # Groups in a single query: the list shows them as chips without N+1 calls.
    groups_by_user: dict[int, list[GroupSummary]] = {u.id: [] for u in users}
    if users:
        rows = (
            db.query(UserGroup.user_id, PeerGroup)
            .join(PeerGroup, PeerGroup.id == UserGroup.group_id)
            .filter(UserGroup.user_id.in_(list(groups_by_user)))
            .all()
        )
        for user_id, group in rows:
            groups_by_user[user_id].append(
                GroupSummary(id=group.id, name=group.name, description=group.description)
            )

    detail_users: list[UserDetailResponse] = []
    for user in users:
        detail = UserDetailResponse.model_validate(user)
        detail.groups = groups_by_user[user.id]
        detail_users.append(detail)
    return detail_users


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Create a new user."""
    if body.password != body.password_confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match",
        )
    
    # Logins are normalized to lowercase in auth_service; store them that way too.
    username = body.username.strip().lower()
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already exists")
    
    if body.email:
        existing_email = db.query(User).filter(User.email == body.email).first()
        if existing_email:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")
    
    # Organization: superadmins may pick one (default: the active one, else Default);
    # everyone else always creates accounts in their own organization.
    if (body.org_id is not None or body.is_superadmin) and not current_user.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Superadmin privileges required")
    target_org = org.target(body.org_id)
    from app.models.organization import Organization
    if db.get(Organization, target_org) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    user = User(
        username=username,
        email=body.email,
        password_hash=hash_password(body.password),
        is_active=body.is_active,
        is_admin=body.is_admin,
        must_change_password=True,
        org_id=target_org,
        is_superadmin=bool(body.is_superadmin and body.is_admin),
    )
    db.add(user)
    db.flush()
    # Default access: everyone belongs to their organization's "All" group unless an admin changes it.
    grant_default_all_group(db, user.id, target_org)
    db.commit()
    db.refresh(user)
    
    audit_log(
        db,
        "user.create",
        user_id=current_user.id,
        target_type="user",
        target_id=user.id,
        details={"username": user.username},
        ip_address=request.client.host if request.client else None,
    )
    return user


@router.get("/{user_id}", response_model=UserDetailResponse)
def get_user(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Get user details including assigned groups."""
    user = _target(db, user_id, org)
    
    # Get user's groups
    user_groups = (
        db.query(PeerGroup)
        .join(UserGroup, UserGroup.group_id == PeerGroup.id)
        .filter(UserGroup.user_id == user_id)
        .all()
    )
    
    response = UserDetailResponse.model_validate(user)
    response.groups = [
        GroupSummary(id=g.id, name=g.name, description=g.description)
        for g in user_groups
    ]
    return response


@router.patch("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    body: UserUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Update user details."""
    user = _target(db, user_id, org, current_user)
    if body.is_superadmin is not None and not current_user.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Superadmin privileges required")
    if body.is_superadmin is False and user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot remove your own superadmin status")
    
    # Prevent self-deactivation
    if user_id == current_user.id and body.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate your own account",
        )
    
    # Prevent removing the last full administrator (is_admin with role admin)
    losing = (body.is_admin is False or (body.role is not None and body.role != "admin"))
    if losing and user.is_admin and user.role == "admin":
        admin_count = db.query(User).filter(User.is_admin == True, User.role == "admin", User.id != user_id).count()  # noqa: E712
        if admin_count == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove admin status from the last admin",
            )
    
    update_data = body.model_dump(exclude_unset=True)
    before = audit_snapshot(user, update_data.keys())
    for field, value in update_data.items():
        setattr(user, field, value)
    
    if "is_active" in update_data:
        user.disabled_by_sync = False  # an admin decided: the directory sync no longer re-enables it
    db.commit()
    db.refresh(user)
    
    audit_log(
        db,
        "user.update",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"fields_updated": list(update_data.keys()), "username": user.username},
        ip_address=request.client.host if request.client else None,
        changes=audit_diff(before, audit_snapshot(user, update_data.keys())),
    )
    return user


@router.post("/{user_id}/disable", response_model=UserResponse)
def disable_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Deactivate a user and invalidate all their sessions."""
    if user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate your own account",
        )
    
    user = _target(db, user_id, org, current_user)
    
    if user.username == "admin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate the default admin account",
        )
    
    if not user.is_active:
        if user.disabled_by_sync:  # the directory sync switched it off: now it stays off by hand
            user.disabled_by_sync = False
            db.commit()
            db.refresh(user)
            return user
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is already inactive")
    
    user.is_active = False
    user.disabled_by_sync = False  # by hand: the directory sync never re-enables it
    db.commit()
    
    # Invalidate all sessions
    revoke_all_user_tokens(db, user_id)
    # Take their devices offline, but keep them (a later re-enable restores access).
    _set_owned_peers_enabled(db, user_id, False)
    
    audit_log(
        db,
        "user.disable",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"username": user.username},
        ip_address=request.client.host if request.client else None,
    )
    return user


@router.post("/{user_id}/enable", response_model=UserResponse)
def enable_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Reactivate a user."""
    user = _target(db, user_id, org, current_user)
    
    if user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is already active")
    
    user.is_active = True
    user.disabled_by_sync = False
    db.commit()
    db.refresh(user)
    # Bring back the devices that were switched off with the account.
    _set_owned_peers_enabled(db, user_id, True)
    
    audit_log(
        db,
        "user.enable",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"username": user.username},
        ip_address=request.client.host if request.client else None,
    )
    return user


@router.post("/{user_id}/reset-password", response_model=UserResponse)
def reset_password(
    user_id: int,
    body: UserResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Admin reset of user password."""
    user = _target(db, user_id, org, current_user)
    
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = True
    db.commit()
    db.refresh(user)
    
    # Invalidate all sessions on password reset
    revoke_all_user_tokens(db, user_id)
    
    audit_log(
        db,
        "user.reset_password",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"username": user.username},
        ip_address=request.client.host if request.client else None,
    )
    return user


@router.post("/{user_id}/change-password", response_model=MessageResponse)
def change_user_password(
    user_id: int,
    body: UserChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change password (user can change their own, admin can change any)."""
    # Users can only change their own password unless they're admin
    if user_id != current_user.id and not (current_user.is_admin and current_user.role == "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    
    from app.dependencies import scope_for
    org = scope_for(request, db, current_user)
    user = _target(db, user_id, org, current_user if user_id != current_user.id else None)
    
    # Verify current password (only for self-change)
    if user_id == current_user.id:
        if not verify_password(body.current_password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect",
            )
    
    if body.new_password != body.new_password_confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New passwords do not match",
        )
    
    if body.current_password == body.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password",
        )
    
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    db.commit()
    
    # Invalidate all sessions on password change
    revoke_all_user_tokens(db, user_id)
    
    audit_log(
        db,
        "auth.password_change",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        ip_address=request.client.host if request.client else None,
    )
    return MessageResponse(message="Password changed successfully")


# ── User-Group Assignment ─────────────────────────────────────

@router.get("/{user_id}/groups", response_model=list[GroupSummary])
def get_user_groups(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Get groups assigned to a user."""
    user = _target(db, user_id, org)
    
    groups = (
        db.query(PeerGroup)
        .join(UserGroup, UserGroup.group_id == PeerGroup.id)
        .filter(UserGroup.user_id == user_id)
        .all()
    )
    
    return [
        GroupSummary(id=g.id, name=g.name, description=g.description)
        for g in groups
    ]


@router.post("/{user_id}/groups", response_model=list[GroupSummary])
def assign_user_groups(
    user_id: int,
    body: UserGroupAssignRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Assign groups to a user (replaces existing assignments)."""
    user = _target(db, user_id, org, current_user)
    
    # Validate all groups exist (in the user's organization)
    groups = db.query(PeerGroup).filter(PeerGroup.id.in_(body.group_ids), PeerGroup.org_id == user.org_id).all()
    if len(groups) != len(body.group_ids):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="One or more groups not found")
    
    # Remove existing assignments
    db.query(UserGroup).filter(UserGroup.user_id == user_id).delete()
    from app.services.sync_service import clear_default_user_peer_groups
    clear_default_user_peer_groups(db, user_id)
    
    # Add new assignments
    for group_id in body.group_ids:
        user_group = UserGroup(user_id=user_id, group_id=group_id)
        db.add(user_group)
    
    db.commit()
    _apply_user_network_changes(db, user_id)
    
    audit_log(
        db,
        "user.groups_updated",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"group_ids": body.group_ids},
        ip_address=request.client.host if request.client else None,
    )
    
    return [
        GroupSummary(id=g.id, name=g.name, description=g.description)
        for g in groups
    ]


@router.put("/{user_id}/groups/{group_id}", response_model=list[GroupSummary])
def add_user_group(
    user_id: int,
    group_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Add one group to a user, keeping the others (idempotent). Used by the Terraform provider."""
    user = _target(db, user_id, org, current_user)
    group = db.query(PeerGroup).filter(PeerGroup.id == group_id, PeerGroup.org_id == user.org_id).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
    added = not db.query(UserGroup).filter(UserGroup.user_id == user_id, UserGroup.group_id == group_id).first()
    if added:
        db.add(UserGroup(user_id=user_id, group_id=group_id))
        from app.services.sync_service import clear_default_user_peer_groups
        clear_default_user_peer_groups(db, user_id)
        db.commit()
        audit_log(
            db,
            "user.group_added",
            user_id=current_user.id,
            target_type="user",
            target_id=user_id,
            details={"group_id": group_id, "group_name": group.name},
            ip_address=request.client.host if request.client else None,
        )
        _apply_user_network_changes(db, user_id)
    groups = (
        db.query(PeerGroup).join(UserGroup, UserGroup.group_id == PeerGroup.id)
        .filter(UserGroup.user_id == user_id).order_by(PeerGroup.name).all()
    )
    return [GroupSummary(id=g.id, name=g.name, description=g.description) for g in groups]


@router.delete("/{user_id}/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_user_group(
    user_id: int,
    group_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Remove a group assignment from a user."""
    user = _target(db, user_id, org, current_user)
    
    group = db.query(PeerGroup).filter(PeerGroup.id == group_id, PeerGroup.org_id == user.org_id).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
    
    db.query(UserGroup).filter(
        UserGroup.user_id == user_id,
        UserGroup.group_id == group_id,
    ).delete()
    from app.services.sync_service import clear_default_user_peer_groups
    clear_default_user_peer_groups(db, user_id)
    db.commit()
    _apply_user_network_changes(db, user_id)
    
    audit_log(
        db,
        "user.group_removed",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"group_id": group_id, "group_name": group.name},
        ip_address=request.client.host if request.client else None,
    )


# ── User-Network Assignment ─────────────────────────────────────

def _apply_user_network_changes(db: Session, user_id: int) -> None:
    from app.services.sync_service import apply_permission_changes, clear_default_user_peer_groups
    clear_default_user_peer_groups(db, user_id)
    db.commit()
    apply_permission_changes(db)


@router.get("/{user_id}/networks", response_model=list[UserNetworkAssignment])
def get_user_networks(
    user_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """List all networks assigned to a user."""
    user = _target(db, user_id, org)
    
    assignments = db.query(UserNetworkAccess).filter(
        UserNetworkAccess.user_id == user_id
    ).all()
    
    result = []
    for a in assignments:
        network = db.query(Network).filter(Network.id == a.network_id).first()
        if network:
            result.append(UserNetworkAssignment(
                id=a.id,
                network_id=a.network_id,
                network_name=network.name,
                subnet=network.subnet,
                network_type=network.network_type,
                action=a.action,
            ))
    return result


@router.post("/{user_id}/networks", response_model=UserNetworkAssignment, status_code=status.HTTP_201_CREATED)
def assign_network_to_user(
    user_id: int,
    body: UserNetworkAssignmentCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Assign a network to a user with allow/deny action."""
    user = _target(db, user_id, org, current_user)
    
    network = db.query(Network).filter(Network.id == body.network_id, Network.org_id == user.org_id).first()
    if not network:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Network not found")
    
    # Check if assignment already exists
    existing = db.query(UserNetworkAccess).filter(
        UserNetworkAccess.user_id == user_id,
        UserNetworkAccess.network_id == body.network_id,
    ).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Network already assigned to this user")
    
    assignment = UserNetworkAccess(
        user_id=user_id,
        network_id=body.network_id,
        action=body.action,
    )
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    
    _apply_user_network_changes(db, user_id)
    
    audit_log(
        db,
        "user.network_assigned",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"network_id": body.network_id, "network_name": network.name, "action": body.action},
        ip_address=request.client.host if request.client else None,
    )
    
    return UserNetworkAssignment(
        id=assignment.id,
        network_id=assignment.network_id,
        network_name=network.name,
        subnet=network.subnet,
        network_type=network.network_type,
        action=assignment.action,
    )


@router.delete("/{user_id}/networks/{network_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_network_from_user(
    user_id: int,
    network_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    """Remove a network assignment from a user."""
    _target(db, user_id, org, current_user)
    assignment = db.query(UserNetworkAccess).filter(
        UserNetworkAccess.user_id == user_id,
        UserNetworkAccess.network_id == network_id,
    ).first()
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Network assignment not found")
    
    db.delete(assignment)
    db.commit()
    _apply_user_network_changes(db, user_id)
    
    audit_log(
        db,
        "user.network_removed",
        user_id=current_user.id,
        target_type="user",
        target_id=user_id,
        details={"network_id": network_id},
        ip_address=request.client.host if request.client else None,
    )


@router.post("/{user_id}/move-org", response_model=UserResponse)
def move_user_to_org(
    user_id: int,
    body: MoveOrgRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_superadmin),
    org: OrgScope = Depends(current_org),
):
    """Superadmins (role admin): move a person, and the devices they own, to another organization."""
    from app.services import org_move

    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu rol no permite hacer este cambio")
    user = _target(db, user_id, org, current_user)
    try:
        result = org_move.move_user(db, user, body.org_id)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except org_move.MoveConflict as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    audit_log(
        db,
        "user.move_org",
        user_id=current_user.id,
        target_type="user",
        target_id=user.id,
        details={"username": user.username, **result},
        changes={"org_id": {"old": result["from_org_id"], "new": body.org_id}},
        ip_address=request.client.host if request.client else None,
        org_id=body.org_id,
    )
    db.refresh(user)
    return user
