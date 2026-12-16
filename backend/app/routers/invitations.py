"""Email invitations (docs/INVITACIONES.md).

* ``/api/v1/invitations``: administrators of the organization (writes: role admin), audited.
* ``/api/auth/invitations/{token}``: public, for the invite page. Rate limited like /login and
  without CSRF (there is no session yet; the token of the link is the secret).
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import current_org, require_admin
from app.models.group import PeerGroup
from app.models.invitation import Invitation
from app.models.organization import Organization
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.invitation import (
    GroupRef,
    InvitationAccept,
    InvitationAccepted,
    InvitationCreate,
    InvitationIssued,
    InvitationOut,
    InvitationPublic,
    InvitationResend,
)
from app.services import invitation_service as svc
from app.services.audit_service import log as audit_log
from app.services.tenancy import OrgScope, get_scoped_or_404, org_names, require_org_refs, scoped

router = APIRouter(prefix="/api/v1/invitations", tags=["invitations"])
public_router = APIRouter(prefix="/api/auth/invitations", tags=["invitations"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def invite_url(request: Request, token: str, db: Session | None = None) -> str:
    """The panel's public URL when set (Settings → Server → Email), else the admin's address."""
    cfg = db.query(ServerConfig).first() if db is not None else None
    base = (cfg.public_url if cfg and cfg.public_url else str(request.base_url)).rstrip("/")
    return f"{base}/invite/{token}"


def _raise(e: svc.InvitationError):
    raise HTTPException(status_code=e.status, detail=e.detail) from None


def _out(db: Session, inv: Invitation, names: dict[int, str] | None = None, detail: bool = True) -> InvitationOut:
    """``detail``: show the SMTP error itself (superadmins); others get ``email_failed``."""
    names = names if names is not None else org_names(db)
    ids = svc.group_ids_of(inv)
    groups = (
        db.query(PeerGroup).filter(PeerGroup.id.in_(ids), PeerGroup.org_id == inv.org_id).order_by(PeerGroup.name).all()
        if ids else []
    )
    creator = db.get(User, inv.created_by) if inv.created_by else None
    accepted = db.get(User, inv.accepted_user_id) if inv.accepted_user_id else None
    return InvitationOut(
        id=inv.id, org_id=inv.org_id, org_name=names.get(inv.org_id), email=inv.email, role=inv.role,
        groups=[GroupRef(id=g.id, name=g.name) for g in groups], language=inv.language,
        status=svc.status_of(inv), created_at=inv.created_at, expires_at=inv.expires_at,
        accepted_at=inv.accepted_at, revoked_at=inv.revoked_at,
        created_by_name=creator.username if creator else None,
        accepted_username=accepted.username if accepted else None,
        email_sent_at=inv.email_sent_at,
        email_error=(inv.email_error if detail else svc.EMAIL_FAILED) if inv.email_error else None,
    )


def _issued(db: Session, request: Request, inv: Invitation, token: str, admin: User) -> InvitationIssued:
    link = invite_url(request, token, db)
    email_status, _ = svc.send_email(db, inv, link)
    db.refresh(inv)
    out = _out(db, inv, detail=bool(admin.is_superadmin))
    return InvitationIssued(**out.model_dump(), token=token, invite_url=link, email_status=email_status)


# ── Admin ────────────────────────────────────────────────────────────────────

@router.get("", response_model=list[InvitationOut])
def list_invitations(
    status_filter: Optional[Literal["pending", "accepted", "expired", "revoked"]] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    rows = scoped(db.query(Invitation), Invitation, org).order_by(Invitation.created_at.desc(), Invitation.id.desc()).all()
    names = org_names(db)
    out = [_out(db, inv, names, detail=bool(admin.is_superadmin)) for inv in rows]
    return [i for i in out if status_filter is None or i.status == status_filter]


@router.post("", response_model=InvitationIssued, status_code=status.HTTP_201_CREATED)
def create_invitation(
    body: InvitationCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    if body.org_id is not None and not admin.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Superadmin privileges required")
    target = org.target(body.org_id)
    if db.get(Organization, target) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    require_org_refs(db, PeerGroup, body.group_ids, target, detail="Group not found")
    try:
        inv, token = svc.create(db, org_id=target, email=body.email, role=body.role, group_ids=body.group_ids,
                                days=body.expires_in_days, language=body.language, created_by=admin.id)
    except svc.InvitationError as e:
        _raise(e)
    out = _issued(db, request, inv, token, admin)
    audit_log(db, "invitation.create", user_id=admin.id, target_type="invitation", target_id=inv.id,
              details={"email": inv.email, "role": inv.role, "group_ids": svc.group_ids_of(inv),
                       "expires_in_days": body.expires_in_days, "email_status": out.email_status},
              ip_address=_ip(request), org_id=inv.org_id)
    return out


@router.post("/{invitation_id}/resend", response_model=InvitationIssued)
def resend_invitation(
    invitation_id: int,
    request: Request,
    body: InvitationResend | None = None,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    body = body or InvitationResend()
    inv = get_scoped_or_404(db, Invitation, invitation_id, org, detail="Invitation not found")
    try:
        token = svc.resend(db, inv, body.expires_in_days, body.language)
    except svc.InvitationError as e:
        _raise(e)
    out = _issued(db, request, inv, token, admin)
    audit_log(db, "invitation.resend", user_id=admin.id, target_type="invitation", target_id=inv.id,
              details={"email": inv.email, "expires_in_days": body.expires_in_days, "email_status": out.email_status},
              ip_address=_ip(request), org_id=inv.org_id)
    return out


@router.post("/{invitation_id}/revoke", response_model=InvitationOut)
def revoke_invitation(
    invitation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    org: OrgScope = Depends(current_org),
):
    inv = get_scoped_or_404(db, Invitation, invitation_id, org, detail="Invitation not found")
    try:
        svc.revoke(db, inv)
    except svc.InvitationError as e:
        _raise(e)
    audit_log(db, "invitation.revoke", user_id=admin.id, target_type="invitation", target_id=inv.id,
              details={"email": inv.email}, ip_address=_ip(request), org_id=inv.org_id)
    return _out(db, inv, detail=bool(admin.is_superadmin))


# ── Public (the invite page) ─────────────────────────────────────────────────

@public_router.get("/{token}", response_model=InvitationPublic)
def read_invitation(token: str, response: Response, db: Session = Depends(get_db)):
    from app.services import oidc_service

    response.headers["Cache-Control"] = "no-store"
    try:
        inv = svc.find_by_token(db, token)
    except svc.InvitationError as e:
        _raise(e)
    org = db.get(Organization, inv.org_id)
    cfg = db.query(ServerConfig).first()
    sso = oidc_service.configured(cfg)
    return InvitationPublic(
        org_name=org.name if org else "NetLoom", email=inv.email, role=inv.role, expires_at=inv.expires_at,
        suggested_username=svc.suggested_username(db, inv.email), sso_enabled=sso,
        sso_label=(cfg.oidc_button_label or "SSO") if sso else None,
    )


@public_router.post("/{token}/accept", response_model=InvitationAccepted)
def accept_invitation(token: str, body: InvitationAccept, request: Request, response: Response,
                      db: Session = Depends(get_db)):
    from app.routers.auth import start_session

    response.headers["Cache-Control"] = "no-store"
    try:
        inv = svc.find_by_token(db, token)
        user = svc.accept_with_password(db, inv, body.username, body.password, body.password_confirm)
    except svc.InvitationError as e:
        _raise(e)
    audit_log(db, "invitation.accept", user_id=user.id, target_type="invitation", target_id=inv.id,
              details={"email": inv.email, "role": inv.role, "method": "password", "username": user.username},
              ip_address=_ip(request), org_id=inv.org_id)
    if user.is_admin:
        start_session(db, user, request, response, method="invitation")
    return InvitationAccepted(username=user.username, dashboard=bool(user.is_admin))
