"""Email invitations (docs/INVITACIONES.md): create, resend, revoke and accept. No HTTP here.

* Token ``nli_<random>``: only its SHA-256 is stored, the link is shown when created or resent.
* One pending invitation per email and organization; never for an email that has an account.
* Accepting creates the account in the invitation's organization with its role, the
  organization's "All" group and the invited groups that still exist.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.group import PeerGroup
from app.models.invitation import Invitation
from app.models.organization import Organization
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "nli_"
ROLES = ("admin", "operator", "viewer", "user")  # user: VPN only, no dashboard
DASHBOARD_ROLES = ("admin", "operator", "viewer")
DEFAULT_DAYS = 7
MAX_DAYS = 30

# Error codes the invite page translates (detail of the HTTP error).
NOT_FOUND = "invitation_not_found"
EXPIRED = "invitation_expired"
REVOKED = "invitation_revoked"
ACCEPTED = "invitation_accepted"
EMAIL_TAKEN = "email_taken"
USERNAME_TAKEN = "username_taken"
PASSWORD_MISMATCH = "password_mismatch"
EMAIL_MISMATCH = "sso_email_mismatch"
EMAIL_UNVERIFIED = "sso_email_unverified"
EMAIL_FAILED = "email_failed"  # what organization admins see instead of the SMTP error
SSO_LINKED = "sso_identity_linked"


class InvitationError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def status_of(inv: Invitation, now: datetime | None = None) -> str:
    if inv.accepted_at:
        return "accepted"
    if inv.revoked_at:
        return "revoked"
    if inv.expires_at <= (now or _now()):
        return "expired"
    return "pending"


def group_ids_of(inv: Invitation) -> list[int]:
    try:
        return [int(g) for g in json.loads(inv.group_ids or "[]")]
    except (TypeError, ValueError):
        return []


def _email_has_account(db: Session, email: str) -> bool:
    return db.query(User.id).filter(func.lower(User.email) == email.lower()).first() is not None


def _pending_for(db: Session, email: str, org_id: int, exclude_id: int | None = None) -> Invitation | None:
    q = db.query(Invitation).filter(
        Invitation.email == email, Invitation.org_id == org_id,
        Invitation.accepted_at.is_(None), Invitation.revoked_at.is_(None), Invitation.expires_at > _now(),
    )
    if exclude_id is not None:
        q = q.filter(Invitation.id != exclude_id)
    return q.first()


# ── Admin side ───────────────────────────────────────────────────────────────

def create(db: Session, *, org_id: int, email: str, role: str, group_ids: list[int], days: int,
           language: str, created_by: int | None) -> tuple[Invitation, str]:
    if role not in ROLES:
        raise InvitationError(422, "Rol inválido")
    if _email_has_account(db, email):
        raise InvitationError(409, "Ya hay una cuenta con ese email")
    if _pending_for(db, email, org_id):
        raise InvitationError(409, "Ya hay una invitación pendiente para ese email: reenviala")
    token = new_token()
    inv = Invitation(
        org_id=org_id, email=email, role=role, group_ids=json.dumps(sorted(set(group_ids))),
        language=language, token_hash=hash_token(token), created_by=created_by,
        expires_at=_now() + timedelta(days=days),
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)
    return inv, token


def resend(db: Session, inv: Invitation, days: int, language: str | None = None) -> str:
    state = status_of(inv)
    if state in ("accepted", "revoked"):
        raise InvitationError(409, "La invitación ya fue aceptada o revocada")
    if _email_has_account(db, inv.email):
        raise InvitationError(409, "Ya hay una cuenta con ese email")
    if _pending_for(db, inv.email, inv.org_id, exclude_id=inv.id):
        raise InvitationError(409, "Ya hay otra invitación pendiente para ese email")
    token = new_token()
    inv.token_hash = hash_token(token)
    inv.expires_at = _now() + timedelta(days=days)
    if language:
        inv.language = language
    inv.email_sent_at = None
    inv.email_error = None
    db.commit()
    db.refresh(inv)
    return token


def revoke(db: Session, inv: Invitation) -> None:
    if inv.accepted_at or inv.revoked_at:
        raise InvitationError(409, "La invitación ya fue aceptada o revocada")
    inv.revoked_at = _now()
    db.commit()


# ── Public side ──────────────────────────────────────────────────────────────

def find_by_token(db: Session, token: str | None) -> Invitation:
    """The pending invitation of a link; 404 unknown token, 410 expired/revoked/used."""
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        raise InvitationError(404, NOT_FOUND)
    inv = db.query(Invitation).filter(Invitation.token_hash == hash_token(token)).first()
    if inv is None:
        raise InvitationError(404, NOT_FOUND)
    state = status_of(inv)
    if state != "pending":
        raise InvitationError(410, {"expired": EXPIRED, "revoked": REVOKED, "accepted": ACCEPTED}[state])
    return inv


def suggested_username(db: Session, email: str) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "-", email.split("@", 1)[0].lower()).strip("-_")[:40]
    if len(base) < 3:
        base = (base + "-user").strip("-")
    name, n = base, 2
    while db.query(User.id).filter(User.username == name).first():
        name = f"{base}-{n}"
        n += 1
    return name


def _create_account(db: Session, inv: Invitation, *, username: str, password_hash: str, auth_source: str,
                    oidc_subject: str | None = None) -> User:
    if _email_has_account(db, inv.email):
        raise InvitationError(409, EMAIL_TAKEN)
    if db.query(User.id).filter(User.username == username).first():
        raise InvitationError(409, USERNAME_TAKEN)
    from app.services.membership import grant_default_all_group

    dashboard = inv.role in DASHBOARD_ROLES
    user = User(
        username=username,
        email=inv.email,
        password_hash=password_hash,
        is_active=True,
        is_admin=dashboard,
        is_superadmin=False,
        # VPN-only people keep the least role, in case an admin later opens the dashboard to them.
        role=inv.role if dashboard else "viewer",
        must_change_password=False,
        onboarding_completed=True,
        auth_source=auth_source,
        oidc_subject=oidc_subject,
        org_id=inv.org_id,
    )
    try:
        db.add(user)
        db.flush()
        grant_default_all_group(db, user.id, inv.org_id)
        wanted = group_ids_of(inv)
        if wanted:
            existing = {g for (g,) in db.query(UserGroup.group_id).filter(UserGroup.user_id == user.id)}
            for (gid,) in db.query(PeerGroup.id).filter(PeerGroup.id.in_(wanted), PeerGroup.org_id == inv.org_id):
                if gid not in existing:
                    db.add(UserGroup(user_id=user.id, group_id=gid))
        inv.accepted_at = _now()
        inv.accepted_user_id = user.id
        db.commit()
    except IntegrityError:  # someone took the username or email at the same moment
        db.rollback()
        raise InvitationError(409, EMAIL_TAKEN if _email_has_account(db, inv.email) else USERNAME_TAKEN) from None
    db.refresh(user)
    try:
        from app.services.sync_service import apply_permission_changes
        apply_permission_changes(db)
    except Exception:  # the account exists; the next apply picks it up
        logger.exception("No se pudieron aplicar los permisos tras aceptar una invitación")
    return user


def accept_with_password(db: Session, inv: Invitation, username: str, password: str, confirm: str) -> User:
    from app.services.auth_service import hash_password

    if password != confirm:
        raise InvitationError(400, PASSWORD_MISMATCH)
    return _create_account(db, inv, username=username.strip().lower(), password_hash=hash_password(password),
                           auth_source="local")


def accept_with_sso(db: Session, inv: Invitation, *, email: str | None, email_verified, subject: str) -> User:
    """The SSO identity whose email is the invited one becomes the account (no local password)."""
    from app.services import identity
    from app.services.auth_service import NO_LOCAL_PASSWORD

    if not email or email.strip().lower() != inv.email:
        raise InvitationError(403, EMAIL_MISMATCH)
    # Only a provider that vouches for the email binds it (some send the claim as a string).
    if not (email_verified is True or (isinstance(email_verified, str) and email_verified.strip().lower() == "true")):
        raise InvitationError(403, EMAIL_UNVERIFIED)
    if db.query(User.id).filter(User.oidc_subject == subject).first():
        raise InvitationError(409, SSO_LINKED)
    return _create_account(db, inv, username=identity._free_username(db, inv.email),
                           password_hash=NO_LOCAL_PASSWORD, auth_source=identity.SSO_SOURCE,
                           oidc_subject=subject)


# ── Email ────────────────────────────────────────────────────────────────────

ROLE_LABELS = {
    "es": {"admin": "administrador", "operator": "operador", "viewer": "solo lectura", "user": "usuario de VPN"},
    "en": {"admin": "administrator", "operator": "operator", "viewer": "read-only", "user": "VPN user"},
}


@dataclass
class Mail:
    subject: str
    text: str
    html: str


def downloads_link(invite_link: str) -> str | None:
    """The public downloads page (docs/DESCARGAS.md) on the same base as the invitation link,
    when the server has at least one app to offer."""
    from app.services import downloads_service

    try:
        if not downloads_service.any_available():
            return None
    except Exception:  # noqa: BLE001 — never blocks the invitation
        return None
    return invite_link.rsplit("/invite/", 1)[0] + "/descargas"


def compose(inv: Invitation, org_name: str, inviter: str | None, link: str, apps_link: str | None = None) -> Mail:
    lang = inv.language if inv.language in ROLE_LABELS else "es"
    role = ROLE_LABELS[lang].get(inv.role, inv.role)
    expires = inv.expires_at.strftime("%Y-%m-%d %H:%M UTC")
    who = inviter or "NetLoom"
    if lang == "en":
        subject = f"You're invited to {org_name} on NetLoom"
        lines = [
            f"{who} invited you to join {org_name} on NetLoom as {role}.",
            "",
            "Open this link to choose your password or sign in with your company account:",
            link,
            "",
            f"The link works once and expires on {expires}.",
            "If you weren't expecting this email, ignore it.",
        ]
        button = "Accept invitation"
        apps = f"Get the app at {apps_link}" if apps_link else None
    else:
        subject = f"Te invitaron a {org_name} en NetLoom"
        lines = [
            f"{who} te invitó a {org_name} en NetLoom como {role}.",
            "",
            "Abrí este enlace para elegir tu contraseña o entrar con la cuenta de tu empresa:",
            link,
            "",
            f"El enlace sirve una sola vez y vence el {expires}.",
            "Si no esperabas este email, ignoralo.",
        ]
        button = "Aceptar la invitación"
        apps = f"Bajá la app desde {apps_link}" if apps_link else None
    text = "\n".join(lines + (["", apps] if apps else [])) + "\n"
    e = html.escape
    body = (
        f"<p>{e(lines[0])}</p><p>{e(lines[2])}</p>"
        f'<p><a href="{e(link, quote=True)}" style="display:inline-block;padding:10px 18px;border-radius:999px;'
        f'background:#2563eb;color:#fff;text-decoration:none;font-weight:bold">{e(button)}</a></p>'
        f'<p style="font-size:12px;color:#555">{e(link)}</p>'
        f'<p style="font-size:12px;color:#555">{e(lines[5])} {e(lines[6])}</p>'
    )
    if apps_link and apps:
        label = apps[: -len(apps_link)]
        body += f'<p>{e(label)}<a href="{e(apps_link, quote=True)}">{e(apps_link)}</a></p>'
    page = (f'<!doctype html><html lang="{lang}"><body style="font-family:system-ui,sans-serif;'
            f'line-height:1.5;max-width:36rem">{body}</body></html>')
    return Mail(subject, text, page)


def send_email(db: Session, inv: Invitation, link: str) -> tuple[str, str | None]:
    """Mail the link if SMTP is configured. Returns (sent|failed|not_configured, error). Never raises."""
    from app.services import mail_service

    cfg = db.query(ServerConfig).first()
    if not mail_service.configured(cfg):
        return "not_configured", None
    org = db.get(Organization, inv.org_id)
    inviter = db.get(User, inv.created_by) if inv.created_by else None
    mail = compose(inv, org.name if org else "NetLoom", (inviter.email or inviter.username) if inviter else None, link,
                   downloads_link(link))
    try:
        mail_service.send(cfg, inv.email, mail.subject, mail.text, mail.html)
    except mail_service.MailError as e:
        logger.warning("No se pudo enviar la invitación %s: %s", inv.id, e)
        inv.email_error = str(e)[:500]
        db.commit()
        return "failed", inv.email_error
    except Exception as e:  # noqa: BLE001 — mail never blocks the invitation
        logger.exception("Fallo inesperado al enviar la invitación")
        inv.email_error = f"Error inesperado: {e}"[:500]
        db.commit()
        return "failed", inv.email_error
    inv.email_sent_at = _now()
    inv.email_error = None
    db.commit()
    return "sent", None
