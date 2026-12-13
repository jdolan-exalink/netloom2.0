from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.services import api_token_service
from app.services.auth_service import DASHBOARD, verify_token
from app.services.tenancy import ORG_HEADER, OrgScope, resolve_scope


def get_current_user(
    db: Session = Depends(get_db),
    netloom_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
) -> User:
    """The dashboard user: session cookie, or a personal API token (``Authorization: Bearer nlt_...``).

    A bearer token is only honoured when it is a personal API token; CSRFMiddleware exempts such
    requests from the double-submit check only when they carry no session cookie.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
    )
    api_token = api_token_service.bearer_from_header(authorization)
    if api_token:
        user = api_token_service.authenticate(db, api_token)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid, expired or revoked API token",
                headers={"WWW-Authenticate": "Bearer"},
            )
    else:
        if not netloom_token:
            raise credentials_exception

        user_id = verify_token(netloom_token, DASHBOARD)
        if user_id is None:
            raise credentials_exception

        user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise credentials_exception
    
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return user


def mfa_setup_pending(db: Session, user: User) -> bool:
    from app.models.server_config import ServerConfig

    if user.totp_enabled or not user.is_admin:
        return False
    cfg = db.query(ServerConfig).first()
    return bool(cfg and cfg.mfa_required)


def require_password_changed(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    if current_user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required before continuing",
        )
    if mfa_setup_pending(db, current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="mfa_setup_required")
    return current_user


def require_admin_account(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> User:
    """An administrator, even before the forced first password change."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    from app.services.rbac import allowed

    if not allowed(current_user.role, request.method, request.url.path, superadmin=bool(current_user.is_superadmin)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu rol no permite hacer este cambio")
    return current_user


def require_admin(
    request: Request,
    current_user: User = Depends(require_password_changed),
) -> User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    from app.services.rbac import allowed

    if not allowed(current_user.role, request.method, request.url.path, superadmin=bool(current_user.is_superadmin)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tu rol no permite hacer este cambio",
        )
    return current_user


def require_superadmin(current_user: User = Depends(require_admin)) -> User:
    """Global (system-wide) administration: organizations, server, backups, SSO, ..."""
    if not current_user.is_superadmin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Superadmin privileges required")
    return current_user


def current_org(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
) -> OrgScope:
    """The organization the request works in (docs/MULTITENANT.md). Used behind require_admin.

    Superadmins choose it with the X-Netloom-Org header (absent: every organization);
    everyone else always works in their own organization and the header is ignored.
    """
    return resolve_scope(db, current_user, request.headers.get(ORG_HEADER))


def scope_for(request: Request, db: Session, user: User) -> OrgScope:
    """The same scope, for endpoints that authenticate with get_current_user only."""
    return resolve_scope(db, user, request.headers.get(ORG_HEADER))
