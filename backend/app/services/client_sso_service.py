"""SSO for the desktop app, brokered by the hub (docs/CLIENT_API.md, "Single sign-on").

The app starts a login and gets a browser link plus a secret. The browser goes through the
panel to the provider and back to the panel's registered callback, which marks the login
authenticated. The app collects the session with its secret, once.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.client_sso_login import ClientSsoLogin
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import oidc_service
from app.services.audit_service import log as audit_log


def sso_available(cfg: ServerConfig | None) -> bool:
    """SSO is configured and the panel's callback is known (saved with the SSO settings)."""
    return bool(oidc_service.configured(cfg) and cfg.oidc_redirect_uri)


TTL = timedelta(minutes=10)
POLL_INTERVAL = 2  # seconds the app waits between polls
STATE_PREFIX = "c."
NO_ACCESS = "Tu cuenta no tiene acceso a la VPN. Pedile a un administrador que te agregue con este email."
PENDING, CONFIRM, AUTHENTICATED, CONSUMED, FAILED = "pending", "confirm", "authenticated", "consumed", "failed"
MAX_CODE_ATTEMPTS = 5
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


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


def _normal_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def start(db: Session, cfg: ServerConfig, public_key: str | None, os_type: str | None,
          start_ip: str | None = None) -> tuple[ClientSsoLogin, str, str]:
    """A new brokered login. Returns the row, the secret and the code the app shows (only their
    hashes are stored)."""
    db.query(ClientSsoLogin).filter(ClientSsoLogin.expires_at < _now() - TTL).delete()  # old rows
    login_id, secret = secrets.token_urlsafe(18), secrets.token_urlsafe(32)
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    row = ClientSsoLogin(
        id=login_id, secret_hash=_hash(secret), state=STATE_PREFIX + login_id,
        nonce=secrets.token_urlsafe(24), verifier=secrets.token_urlsafe(48),
        public_key=public_key, os=(os_type or None) and os_type[:20], start_ip=start_ip,
        user_code_hash=_hash(code), attempts=0, status=PENDING, expires_at=_now() + TTL,
    )
    db.add(row)
    db.commit()
    return row, secret, f"{code[:3]}-{code[3:]}"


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
    verified = claims.get("email_verified") is True  # a missing claim is not a verified email
    owner = None
    if not user and email and verified:
        owner = db.query(User).filter(func.lower(User.email) == email).first()
        if owner and not (owner.oidc_subject and owner.oidc_subject != sub):
            user = owner
            user.oidc_subject = sub  # linked: later sign-ins match by subject
        # else: linked to another SSO account — only an admin changes that
    if not user and not owner and email and verified and cfg.oidc_client_autoprovision:
        org_id = identity.org_for_email(db, email)
        if org_id is not None:
            user = identity.provision_vpn_user(db, email, sub, org_id)
            audit_log(db, "client.sso_provisioned", user_id=user.id, target_type="user", target_id=user.id,
                      details={"email": email}, org_id=org_id)
    if not user or not user.is_active:
        audit_log(db, "client.sso_refused", details={"subject": sub, "email": email})
        raise SsoError(NO_ACCESS, 401)
    return user


def callback(db: Session, cfg: ServerConfig, state: str, code: str, error: str = "") -> tuple[ClientSsoLogin, str | None]:
    """The provider sent the browser back for an app login. Marks it waiting for the code
    (returns the browser's confirmation token, for a cookie) or failed (``error``: the provider
    refused). Raises SsoError when the login is unknown, expired or already past this step."""
    row = _live(db, state[len(STATE_PREFIX):])
    if row.status != PENDING:
        raise SsoError("Este inicio de sesión ya se usó: empezá de nuevo desde la app", 400)
    if error or not code:
        row.status, row.message = FAILED, f"El proveedor no inició la sesión: {error or 'sin código'}"[:300]
        db.commit()
        return row, None
    try:
        claims = oidc_service.finish(cfg, code, cfg.oidc_redirect_uri, row.verifier, row.nonce)
        user = identify(db, cfg, claims)
    except (oidc_service.OidcError, SsoError) as e:
        row.status, row.message = FAILED, str(e)[:300]
        db.commit()
        return row, None
    token = secrets.token_urlsafe(32)
    row.status, row.user_id, row.confirm_hash = CONFIRM, user.id, _hash(token)
    db.commit()
    return row, token


def confirm(db: Session, login_id: str, code: str, token: str | None) -> ClientSsoLogin:
    """The person typed the app's code in the browser that signed in. Raises SsoError: 403 not
    that browser, 400 wrong code (the login fails after MAX_CODE_ATTEMPTS), 410/404 as _live."""
    row = _live(db, login_id)
    if row.status != CONFIRM:
        raise SsoError("Este inicio de sesión ya no espera el código: empezá de nuevo desde la app", 400)
    if not token or not row.confirm_hash or not hmac.compare_digest(row.confirm_hash, _hash(token)):
        raise SsoError("Confirmá desde el mismo navegador donde iniciaste sesión", 403)
    if not hmac.compare_digest(row.user_code_hash, _hash(_normal_code(code))):
        row.attempts = (row.attempts or 0) + 1
        if row.attempts >= MAX_CODE_ATTEMPTS:
            row.status, row.message = FAILED, "Demasiados códigos equivocados: empezá de nuevo desde la app"
        db.commit()
        raise SsoError("El código no coincide con el que muestra la app", 400)
    row.status, row.confirm_hash = AUTHENTICATED, None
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
    if row.status in (PENDING, CONFIRM):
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
    """Another device of the person is connected (409): let the app retry while it lasts."""
    db.query(ClientSsoLogin).filter(ClientSsoLogin.id == row.id).update(
        {ClientSsoLogin.status: AUTHENTICATED}, synchronize_session=False)
    db.commit()


def fail(db: Session, row: ClientSsoLogin, message: str) -> None:
    """The session cannot be issued and retrying would not change that."""
    db.query(ClientSsoLogin).filter(ClientSsoLogin.id == row.id).update(
        {ClientSsoLogin.status: FAILED, ClientSsoLogin.message: message[:300]}, synchronize_session=False)
    db.commit()
