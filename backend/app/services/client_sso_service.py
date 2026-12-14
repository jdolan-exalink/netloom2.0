"""SSO for the desktop app, brokered by the hub (docs/CLIENT_API.md, "Single sign-on").

The app starts a login and gets a browser link plus a secret. The browser goes through the
panel to the provider and back to the panel's registered callback, which marks the login
authenticated. The app collects the session with its secret, once.
"""
from __future__ import annotations

from app.models.server_config import ServerConfig
from app.services import oidc_service


def sso_available(cfg: ServerConfig | None) -> bool:
    """SSO is configured and the panel's callback is known (saved with the SSO settings)."""
    return bool(oidc_service.configured(cfg) and cfg.oidc_redirect_uri)


import hashlib  # noqa: E402
import hmac  # noqa: E402
import secrets  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

from sqlalchemy import func  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.client_sso_login import ClientSsoLogin  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.audit_service import log as audit_log  # noqa: E402

TTL = timedelta(minutes=10)
POLL_INTERVAL = 2  # seconds the app waits between polls
STATE_PREFIX = "c."
NO_ACCESS = "Tu cuenta no tiene acceso a la VPN. Pedile a un administrador que te agregue con este email."
PENDING, AUTHENTICATED, CONSUMED, FAILED = "pending", "authenticated", "consumed", "failed"


class SsoError(Exception):
    """``status``: the HTTP status the API answers with."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like every DateTime column


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def is_client_state(state: str) -> bool:
    return state.startswith(STATE_PREFIX)


def browser_url(cfg: ServerConfig, login_id: str) -> str:
    """The panel's address (from its registered callback) + the path that opens the provider."""
    parts = urlsplit(cfg.oidc_redirect_uri)
    return f"{parts.scheme}://{parts.netloc}/api/auth/oidc/client/{login_id}"


def start(db: Session, cfg: ServerConfig, public_key: str | None, os_type: str | None) -> tuple[ClientSsoLogin, str]:
    """A new brokered login. Returns the row and the secret (only its hash is stored)."""
    db.query(ClientSsoLogin).filter(ClientSsoLogin.expires_at < _now() - TTL).delete()  # old rows
    login_id, secret = secrets.token_urlsafe(18), secrets.token_urlsafe(32)
    row = ClientSsoLogin(
        id=login_id, secret_hash=_hash(secret), state=STATE_PREFIX + login_id,
        nonce=secrets.token_urlsafe(24), verifier=secrets.token_urlsafe(48),
        public_key=public_key, os=(os_type or None) and os_type[:20], status=PENDING,
        expires_at=_now() + TTL,
    )
    db.add(row)
    db.commit()
    return row, secret


def _live(db: Session, login_id: str) -> ClientSsoLogin:
    row = db.get(ClientSsoLogin, login_id)
    if row is None:
        raise SsoError("Este inicio de sesión no existe", 404)
    if row.expires_at < _now():
        raise SsoError("El inicio de sesión venció: empezá de nuevo desde la app", 410)
    return row


def provider_url(db: Session, cfg: ServerConfig, login_id: str) -> str:
    """Where the browser goes: the provider, with the panel's registered callback."""
    row = _live(db, login_id)
    if row.status != PENDING:
        raise SsoError("Este inicio de sesión ya se usó: empezá de nuevo desde la app", 410)
    return oidc_service.begin(cfg, cfg.oidc_redirect_uri, row.state, row.nonce, row.verifier).url


def identify(db: Session, cfg: ServerConfig, claims: dict) -> User:
    """The person behind verified claims: linked subject, verified email, or a new VPN user of the
    organization owning the email's domain. Raises SsoError(NO_ACCESS)."""
    from app.services import identity

    sub = oidc_service.subject(cfg, claims)
    user = db.query(User).filter(User.oidc_subject == sub).first()
    email = (claims.get("email") or "").lower()
    if not user and email and claims.get("email_verified", True):
        user = db.query(User).filter(func.lower(User.email) == email).first()
        if user:
            user.oidc_subject = sub  # linked: later sign-ins match by subject
    if not user and email and claims.get("email_verified") is True and cfg.oidc_client_autoprovision:
        org_id = identity.org_for_email(db, email)
        if org_id is not None:
            user = identity.provision_vpn_user(db, email, sub, org_id)
            audit_log(db, "client.sso_provisioned", user_id=user.id, target_type="user", target_id=user.id,
                      details={"email": email}, org_id=org_id)
    if not user or not user.is_active:
        audit_log(db, "client.sso_refused", details={"subject": sub, "email": email})
        raise SsoError(NO_ACCESS, 401)
    return user


def callback(db: Session, cfg: ServerConfig, state: str, code: str, error: str = "") -> ClientSsoLogin:
    """The provider sent the browser back for an app login. Marks it authenticated or failed
    (``error``: the provider refused). Raises SsoError when the login is unknown, expired or
    already past this step."""
    row = _live(db, state[len(STATE_PREFIX):])
    if row.status != PENDING:
        raise SsoError("Este inicio de sesión ya se usó: empezá de nuevo desde la app", 400)
    if error or not code:
        row.status, row.message = FAILED, f"El proveedor no inició la sesión: {error or 'sin código'}"[:300]
        db.commit()
        return row
    try:
        claims = oidc_service.finish(cfg, code, cfg.oidc_redirect_uri, row.verifier, row.nonce)
        user = identify(db, cfg, claims)
    except (oidc_service.OidcError, SsoError) as e:
        row.status, row.message = FAILED, str(e)[:300]
        db.commit()
        return row
    row.status, row.user_id = AUTHENTICATED, user.id
    db.commit()
    return row


def claim(db: Session, login_id: str, secret: str) -> ClientSsoLogin | None:
    """The app asks for its login. None while pending; the row (status consumed) once, when
    authenticated. Raises SsoError: 404 unknown/wrong secret, 401 failed, 410 expired/collected."""
    row = db.get(ClientSsoLogin, login_id)
    if row is None or not hmac.compare_digest(row.secret_hash, _hash(secret or "")):
        raise SsoError("Este inicio de sesión no existe", 404)
    if row.status == CONSUMED:
        raise SsoError("Este inicio de sesión ya se usó", 410)
    if row.expires_at < _now():
        raise SsoError("El inicio de sesión venció: empezá de nuevo desde la app", 410)
    if row.status == FAILED:
        raise SsoError(row.message or NO_ACCESS, 401)
    if row.status == PENDING:
        return None
    # authenticated -> consumed exactly once, even with two polls racing
    taken = db.query(ClientSsoLogin).filter(ClientSsoLogin.id == row.id, ClientSsoLogin.status == AUTHENTICATED) \
        .update({ClientSsoLogin.status: CONSUMED}, synchronize_session=False)
    db.commit()
    if taken != 1:
        raise SsoError("Este inicio de sesión ya se usó", 410)
    db.refresh(row)
    return row


def release(db: Session, row: ClientSsoLogin) -> None:
    """The session could not be issued (e.g. another device is connected): let the app retry."""
    db.query(ClientSsoLogin).filter(ClientSsoLogin.id == row.id).update(
        {ClientSsoLogin.status: AUTHENTICATED}, synchronize_session=False)
    db.commit()
