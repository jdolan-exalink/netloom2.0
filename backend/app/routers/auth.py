import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    MessageResponse,
    UserResponse,
)
from app.schemas.user import TokenResponse
from app.services.audit_service import log as audit_log
from app.services.auth_service import (
    NO_LOCAL_PASSWORD,
    authenticate_user,
    create_access_token,
    create_refresh_token,
    hash_password,
    revoke_all_user_tokens,
    revoke_refresh_token,
    verify_password,
    verify_refresh_token,
)
from app.services import ad_service, ad_mapping_service

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "netloom_token"
REFRESH_COOKIE_NAME = "netloom_refresh"
CSRF_COOKIE_NAME = "csrf_token"
COOKIE_MAX_AGE = 60 * settings.access_token_expire_minutes  # Access token lifetime in seconds
REFRESH_COOKIE_MAX_AGE = 60 * 60 * 24 * settings.refresh_token_expire_days  # Refresh token lifetime in seconds


def check_second_factor(db: Session, user: User, otp: str | None) -> None:
    """Accounts with MFA need a valid TOTP or an unused recovery code."""
    if not user.totp_enabled:
        return
    if not otp:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="mfa_required")
    from app.services import totp
    from app.utils import secret_box

    try:
        secret = secret_box.decrypt(user.totp_secret, secret_box.TOTP)
    except secret_box.SecretUnavailable:
        secret = ""
    if secret and totp.verify(secret, otp):
        return
    remaining = totp.use_recovery_code(user.recovery_codes, otp)
    if remaining is not None:
        user.recovery_codes = remaining
        db.commit()
        audit_log(db, "auth.recovery_code_used", user_id=user.id, target_type="user", target_id=user.id)
        return
    user.failed_login_count += 1
    user.last_failed_login_at = datetime.now(timezone.utc)
    db.commit()
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="mfa_invalid")


def start_session(db: Session, user: User, request: Request, response: Response, method: str = "password") -> TokenResponse:
    """Issue the session cookies (access, refresh, CSRF) after every check has passed."""
    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(
        db,
        user.id,
        user_agent=request.headers.get("user-agent"),
    )

    response.set_cookie(
        key=COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=COOKIE_MAX_AGE,
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=REFRESH_COOKIE_MAX_AGE,
    )
    # CSRF token: readable by JS (not httpOnly)
    csrf_token = secrets.token_hex(32)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=COOKIE_MAX_AGE,
    )

    audit_log(
        db,
        "auth.login",
        user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"method": method, "mfa": bool(user.totp_enabled)},
    )
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=COOKIE_MAX_AGE,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    cfg = db.query(ServerConfig).first()
    ad_enabled = cfg.ad_enabled if cfg else False
    auth_method = body.auth_method or "auto"

    user = None
    auth_source = "local"

    use_ad = ad_enabled and auth_method in ("auto", "ad")
    use_local = not ad_enabled or auth_method in ("local", "auto")

    if use_ad:
        cfg = db.query(ServerConfig).first()
        require_membership = cfg.ad_require_membership if cfg else True
        
        try:
            ad_result = ad_service.authenticate_ad(db, body.username, body.password)
            if ad_result:
                auth_source = "ad"
                mappings = ad_mapping_service.matching_mappings(db, ad_result.get("ad_groups", []))
                netloom_groups = ad_mapping_service.groups_for_mappings(db, mappings)
                
                if require_membership and not netloom_groups:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="User not member of any mapped AD group",
                    )
                
                # The canonical account name (sAMAccountName, lowercase), like the client login:
                # the directory sync matches people by it.
                canonical = str(ad_result.get("username") or body.username).split("\\")[-1].lower()
                user = db.query(User).filter(User.username == canonical).first()
                if not user:
                    user = db.query(User).filter(User.username == body.username).first()
                if not user:
                    user = User(
                        username=canonical,
                        password_hash=NO_LOCAL_PASSWORD,
                        is_active=True,
                        # New people land in their mapping's organization (docs/MULTITENANT.md).
                        org_id=ad_mapping_service.org_for_mappings(mappings),
                    )
                    db.add(user)
                    db.commit()
                    db.refresh(user)
                if user.auth_source == "scim":
                    # Provisioned by an identity provider (maybe of another organization): it signs in
                    # by SSO, and an AD account with the same name must never take it.
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="This account is provisioned by SCIM: sign in with SSO",
                    )
                if not user.is_active:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="User account is inactive",
                    )
                user.last_login_at = datetime.now(timezone.utc)
                user.auth_source = "ad"
                db.commit()
        except ad_service.ADAuthenticationError:
            if auth_method == "ad":
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid AD credentials",
                )
            use_local = True

    if use_local and not user:
        user = authenticate_user(db, body.username, body.password)
        if user:
            auth_source = "local"

    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    if not user.is_admin:
        # The dashboard is for administrators; device owners use the client API.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can sign in to the dashboard",
        )

    check_second_factor(db, user, body.otp)
    return start_session(db, user, request, response)


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Refresh access token using refresh token with rotation."""
    old_refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not old_refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing",
        )

    refresh_record = verify_refresh_token(db, old_refresh_token)
    if not refresh_record:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    # Revoke old refresh token (rotation)
    revoke_refresh_token(db, old_refresh_token)

    # Check if user is still active
    user = db.query(User).filter(User.id == refresh_record.user_id).first()
    if not user or not user.is_active or not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive",
        )

    # Issue new tokens
    access_token = create_access_token(user.id)
    new_refresh_token = create_refresh_token(
        db,
        user.id,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )

    response.set_cookie(
        key=COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=COOKIE_MAX_AGE,
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=new_refresh_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=REFRESH_COOKIE_MAX_AGE,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        expires_in=COOKIE_MAX_AGE,
    )


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if refresh_token:
        revoke_refresh_token(db, refresh_token)
    
    audit_log(db, "auth.logout", user_id=current_user.id, target_type="user", target_id=current_user.id)
    response.delete_cookie(COOKIE_NAME)
    response.delete_cookie(REFRESH_COOKIE_NAME)
    response.delete_cookie(CSRF_COOKIE_NAME)
    return MessageResponse(message="Logged out")


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    if body.current_password == body.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password",
        )

    current_user.password_hash = hash_password(body.new_password)
    current_user.must_change_password = False
    db.commit()

    # Invalidate all sessions on password change
    revoke_all_user_tokens(db, current_user.id)

    audit_log(
        db,
        "auth.password_change",
        user_id=current_user.id,
        target_type="user",
        target_id=current_user.id,
        ip_address=request.client.host if request.client else None,
    )
    return MessageResponse(message="Password changed successfully")


@router.get("/me")
def me(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> UserResponse:
    from app.dependencies import mfa_setup_pending

    out = UserResponse.model_validate(current_user)
    out.mfa_setup_required = mfa_setup_pending(db, current_user)
    return out


# ── Second factor (TOTP) ──────────────────────────────────────────────────────

from pydantic import BaseModel  # noqa: E402

from app.dependencies import require_admin, require_admin_account  # noqa: E402


class MfaCode(BaseModel):
    code: str


class MfaDisable(BaseModel):
    password: str
    code: str


@router.post("/mfa/setup")
def mfa_setup(db: Session = Depends(get_db), current_user: User = Depends(require_admin_account)):
    """A fresh secret to scan; MFA stays off until /mfa/enable confirms a code."""
    from app.services import totp
    from app.utils import secret_box

    if current_user.totp_enabled:
        raise HTTPException(status_code=409, detail="La verificación en dos pasos ya está activa")
    secret = totp.new_secret()
    current_user.totp_secret = secret_box.encrypt(secret, secret_box.TOTP)
    db.commit()
    uri = totp.provisioning_uri(secret, current_user.email or current_user.username)
    return {"secret": secret, "uri": uri, "qr_svg": _qr_svg(uri)}


def _qr_svg(data: str) -> str:
    import io

    import qrcode
    import qrcode.image.svg

    buf = io.BytesIO()
    qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2).save(buf)
    return buf.getvalue().decode()


@router.post("/mfa/enable")
def mfa_enable(body: MfaCode, db: Session = Depends(get_db), current_user: User = Depends(require_admin_account)):
    from app.services import totp
    from app.utils import secret_box

    if current_user.totp_enabled:
        raise HTTPException(status_code=409, detail="La verificación en dos pasos ya está activa")
    try:
        secret = secret_box.decrypt(current_user.totp_secret, secret_box.TOTP)
    except secret_box.SecretUnavailable:
        raise HTTPException(status_code=409, detail="Primero generá el código QR") from None
    if not totp.verify(secret, body.code):
        raise HTTPException(status_code=400, detail="El código no es válido. Revisá la hora del teléfono.")
    codes, hashes = totp.new_recovery_codes()
    current_user.totp_enabled = True
    current_user.recovery_codes = hashes
    db.commit()
    audit_log(db, "auth.mfa_enabled", user_id=current_user.id, target_type="user", target_id=current_user.id)
    return {"recovery_codes": codes}


@router.post("/mfa/disable")
def mfa_disable(body: MfaDisable, db: Session = Depends(get_db), current_user: User = Depends(require_admin_account)):
    if not current_user.totp_enabled:
        return {"detail": "ok"}
    if current_user.password_hash == NO_LOCAL_PASSWORD or not verify_password(body.password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="La contraseña no es correcta")
    try:
        check_second_factor(db, current_user, body.code)
    except HTTPException:
        raise HTTPException(status_code=400, detail="El código no es válido") from None
    _clear_mfa(current_user)
    db.commit()
    audit_log(db, "auth.mfa_disabled", user_id=current_user.id, target_type="user", target_id=current_user.id)
    return {"detail": "ok"}


def _clear_mfa(user: User) -> None:
    user.totp_enabled = False
    user.totp_secret = None
    user.recovery_codes = None


@router.post("/mfa/reset/{user_id}")
def mfa_reset(user_id: int, db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    """An administrator removes someone's second factor (lost phone)."""
    if admin.role != "admin":
        raise HTTPException(status_code=403, detail="Tu rol no permite hacer este cambio")
    user = db.get(User, user_id)
    # Organization admins only reach their organization's accounts, and never a superadmin's.
    if not user or (not admin.is_superadmin and (user.org_id != admin.org_id or user.is_superadmin)):
        raise HTTPException(status_code=404, detail="User not found")
    _clear_mfa(user)
    db.commit()
    audit_log(db, "auth.mfa_reset", user_id=admin.id, target_type="user", target_id=user_id)
    return {"detail": "ok"}


# ── Single sign-on (OpenID Connect) ────────────────────────────────────────────

from fastapi.responses import RedirectResponse  # noqa: E402

OIDC_COOKIE = "netloom_oidc"


def _redirect_uri(request: Request) -> str:
    return str(request.url_for("oidc_callback"))


@router.get("/oidc/info")
def oidc_info(db: Session = Depends(get_db)):
    """Public: whether the login page shows the SSO button, and its label."""
    from app.services import oidc_service

    cfg = db.query(ServerConfig).first()
    on = oidc_service.configured(cfg)
    return {"enabled": on, "label": (cfg.oidc_button_label if on and cfg.oidc_button_label else "SSO") if on else None}


def _invite_page(token: str, error: str | None = None) -> str:
    """The invite page of a link (docs/INVITACIONES.md), with an SSO error to show."""
    import urllib.parse

    path = "/invite/" + urllib.parse.quote(token[:200], safe="")
    return f"{path}?sso_error={_q(error)}" if error else path


@router.get("/oidc/start")
def oidc_start(request: Request, invite: str = "", db: Session = Depends(get_db)):
    """``invite``: accepting an invitation with SSO; the token rides in the signed state cookie."""
    from app.services import invitation_service, oidc_service
    from app.services.auth_service import sign_state

    cfg = db.query(ServerConfig).first()
    if not oidc_service.configured(cfg):
        raise HTTPException(status_code=404, detail="SSO no configurado")
    if invite:
        try:
            invitation_service.find_by_token(db, invite)
        except invitation_service.InvitationError as e:
            return RedirectResponse(_invite_page(invite, e.detail), status_code=303)
    try:
        flow = oidc_service.begin(cfg, _redirect_uri(request))
    except oidc_service.OidcError as e:
        target = _invite_page(invite, str(e)) if invite else f"/login?sso_error={_q(str(e))}"
        return RedirectResponse(target, status_code=303)
    resp = RedirectResponse(flow.url, status_code=303)
    data = {"s": flow.state, "n": flow.nonce, "v": flow.verifier}
    if invite:
        data["t"] = invite
    resp.set_cookie(OIDC_COOKIE, sign_state(data),
                    httponly=True, secure=request.url.scheme == "https", samesite="lax", max_age=600)
    return resp


def _q(text: str) -> str:
    import urllib.parse

    return urllib.parse.quote(text[:200])


CONFIRM_COOKIE = "netloom_sso_confirm"
CONFIRM_PATH = "/api/auth/oidc/client"


def _app_page(title: str, text: str, status_code: int = 200, extra: str = ""):
    """The page the browser shows during an SSO sign-in from the app. ``extra``: trusted HTML."""
    import html

    from fastapi.responses import HTMLResponse

    return HTMLResponse(
        f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>NetLoom</title></head>
<body style="font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1.5rem;line-height:1.5">
<h1 style="font-size:1.4rem">{html.escape(title)}</h1><p>{html.escape(text)}</p>{extra}</body></html>""",
        status_code=status_code,
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


def _code_page(db: Session, row, error: str | None = None, status_code: int = 200):
    """Ask for the code the app shows, with what started the login, so a link someone else
    started is not completed by just signing in."""
    import html

    from app.models.user import User

    user = db.get(User, row.user_id)
    who = (user.email or user.username) if user else ""
    started = row.created_at.strftime("%Y-%m-%d %H:%M UTC") if row.created_at else ""
    facts = "".join(
        f"<li>{html.escape(k)}: <b>{html.escape(v)}</b></li>"
        for k, v in (("Cuenta", who), ("Equipo", row.os or "sin dato"), ("Desde la IP", row.start_ip or "sin dato"),
                     ("Iniciado", started)) if v
    )
    err = f'<p role="alert" style="color:#b3261e">{html.escape(error)}</p>' if error else ""
    form = f"""<ul>{facts}</ul>{err}
<form method="post" action="{CONFIRM_PATH}/{html.escape(row.id)}/confirm">
<label for="code">Código que muestra la app</label><br>
<input id="code" name="code" autocomplete="off" autofocus required maxlength="12"
 style="font-size:1.4rem;letter-spacing:.2em;margin:.5rem 0;padding:.4rem;width:10rem"><br>
<button type="submit" style="font-size:1rem;padding:.5rem 1rem">Confirmar</button></form>"""
    return _app_page(
        "Confirmá que sos vos",
        "Escribí el código que muestra la app NetLoom en tu equipo. Si no empezaste vos este inicio "
        "de sesión, o alguien te pasó el código o el enlace, cerrá esta página: le estarías dando "
        "tu acceso a la VPN.",
        status_code, form,
    )


@router.get("/oidc/client/{login_id}")
def oidc_client_start(login_id: str, db: Session = Depends(get_db)):
    """Opened by the app in the system browser: on to the provider (docs/CLIENT_API.md, SSO)."""
    from app.services import client_sso_service, oidc_service

    cfg = db.query(ServerConfig).first()
    if not client_sso_service.sso_available(cfg):
        return _app_page("SSO no disponible", "El inicio de sesión con SSO no está configurado.", 404)
    try:
        url = client_sso_service.provider_url(db, cfg, login_id)
    except client_sso_service.SsoError as e:
        return _app_page("No se pudo iniciar sesión", str(e), e.status)
    except oidc_service.OidcError as e:
        return _app_page("No se pudo iniciar sesión", str(e), 502)
    return RedirectResponse(url, status_code=303)


def _client_callback(request: Request, db: Session, state: str, code: str, error: str):
    from app.services import client_sso_service

    cfg = db.query(ServerConfig).first()
    if not client_sso_service.sso_available(cfg):
        return _app_page("SSO no disponible", "El inicio de sesión con SSO no está configurado.", 404)
    try:
        row, token = client_sso_service.callback(db, cfg, state, code, error)
    except client_sso_service.SsoError as e:
        return _app_page("No se pudo iniciar sesión", str(e), e.status)
    if row.status != client_sso_service.CONFIRM:
        return _app_page("No se pudo iniciar sesión", row.message or client_sso_service.NO_ACCESS, 403)
    page = _code_page(db, row)
    # Only this browser can confirm; SameSite=Strict keeps cross-site forms from carrying it.
    page.set_cookie(CONFIRM_COOKIE, token, max_age=int(client_sso_service.TTL.total_seconds()), path=CONFIRM_PATH,
                    httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return page


@router.post("/oidc/client/{login_id}/confirm")
async def oidc_client_confirm(login_id: str, request: Request, db: Session = Depends(get_db)):
    """The person typed the app's code in the browser that signed in."""
    from app.models.client_sso_login import ClientSsoLogin
    from app.services import client_sso_service

    origin = request.headers.get("origin")
    if origin and origin != "null" and origin.rstrip("/") != str(request.base_url).rstrip("/"):
        return _app_page("No se pudo iniciar sesión", "Confirmá desde la página de NetLoom.", 403)
    form = await request.form()
    code = str(form.get("code") or "")[:32]
    try:
        client_sso_service.confirm(db, login_id, code, request.cookies.get(CONFIRM_COOKIE))
    except client_sso_service.SsoError as e:
        row = db.get(ClientSsoLogin, login_id)
        if e.status == 400 and row is not None and row.status == client_sso_service.CONFIRM:
            return _code_page(db, row, str(e), 400)  # wrong code: try again
        return _app_page("No se pudo iniciar sesión", str(e), e.status)
    page = _app_page("Listo", "Ya iniciaste sesión: volvé a la app NetLoom.")
    page.delete_cookie(CONFIRM_COOKIE, path=CONFIRM_PATH)
    return page


@router.get("/oidc/callback", name="oidc_callback")
def oidc_callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    from app.services import client_sso_service, oidc_service
    from app.services.auth_service import read_state

    if client_sso_service.is_client_state(state):  # a sign-in from the app, brokered by the hub
        return _client_callback(request, db, state, code, error)

    saved = read_state(request.cookies.get(OIDC_COOKIE, ""))
    invite = (saved or {}).get("t") or ""

    def fail(msg: str) -> RedirectResponse:
        target = _invite_page(invite, msg) if invite else f"/login?sso_error={_q(msg)}"
        r = RedirectResponse(target, status_code=303)
        r.delete_cookie(OIDC_COOKIE)
        return r

    if error:
        return fail(error)
    cfg = db.query(ServerConfig).first()
    if not oidc_service.configured(cfg) or not saved or saved.get("s") != state or not code:
        return fail("La sesión de inicio expiró. Probá de nuevo.")
    try:
        claims = oidc_service.finish(cfg, code, _redirect_uri(request), saved["v"], saved["n"])
    except oidc_service.OidcError as e:
        return fail(str(e))
    sub = oidc_service.subject(cfg, claims)
    if invite:
        return _accept_invitation_sso(request, db, invite, claims, sub, fail)
    user = db.query(User).filter(User.oidc_subject == sub).first()
    email = (claims.get("email") or "").lower()
    if not user and email and claims.get("email_verified", True):
        user = db.query(User).filter(func.lower(User.email) == email).first()
        if user:
            user.oidc_subject = sub  # linked: later sign-ins match by subject
    if not user and email and claims.get("email_verified") is True:
        # Nobody has this email yet: an organization that owns its domain gets a read-only
        # account for it (docs/MULTITENANT.md). Existing accounts above keep their organization.
        from app.services import identity

        org_id = identity.org_for_email(db, email)
        if org_id is not None:
            user = identity.provision_sso_user(db, email, sub, org_id)
            db.commit()
            audit_log(db, "auth.sso_provisioned", user_id=user.id, target_type="user", target_id=user.id,
                      details={"email": email, "role": user.role}, org_id=org_id)
    if not user or not user.is_active or not user.is_admin:
        audit_log(db, "auth.sso_refused", details={"subject": sub, "email": email})
        return fail("Tu cuenta no tiene acceso al panel. Pedile a un administrador que te agregue con este email.")
    redirect = RedirectResponse("/", status_code=303)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    start_session(db, user, request, redirect, method="oidc")
    redirect.delete_cookie(OIDC_COOKIE)
    return redirect


def _accept_invitation_sso(request: Request, db: Session, token: str, claims: dict, sub: str, fail):
    """The invitation becomes an account bound to this SSO identity (its email must be the invited one)."""
    from app.services import invitation_service

    inv = None
    try:
        inv = invitation_service.find_by_token(db, token)
        user = invitation_service.accept_with_sso(
            db, inv, email=claims.get("email"), email_verified=claims.get("email_verified"), subject=sub)
    except invitation_service.InvitationError as e:
        audit_log(db, "invitation.sso_refused", target_type="invitation" if inv else None,
                  target_id=inv.id if inv else None,
                  details={"subject": sub, "email": claims.get("email"), "reason": e.detail},
                  ip_address=request.client.host if request.client else None,
                  org_id=inv.org_id if inv else None)
        return fail(e.detail)
    audit_log(db, "invitation.accept", user_id=user.id, target_type="invitation", target_id=inv.id,
              details={"email": inv.email, "role": inv.role, "method": "oidc", "username": user.username},
              ip_address=request.client.host if request.client else None, org_id=inv.org_id)
    if not user.is_admin:  # VPN only: they sign in from the app
        r = RedirectResponse("/invite/done?sso=1", status_code=303)
        r.delete_cookie(OIDC_COOKIE)
        return r
    redirect = RedirectResponse("/", status_code=303)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    start_session(db, user, request, redirect, method="oidc")
    redirect.delete_cookie(OIDC_COOKIE)
    return redirect


from sqlalchemy import func  # noqa: E402
