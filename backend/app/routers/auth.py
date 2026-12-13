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
                netloom_groups = ad_mapping_service.map_ad_groups_to_netloom(db, ad_result.get("ad_groups", []))
                
                if require_membership and not netloom_groups:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="User not member of any mapped AD group",
                    )
                
                user = db.query(User).filter(User.username == body.username).first()
                if not user:
                    user = User(
                        username=body.username,
                        password_hash=NO_LOCAL_PASSWORD,
                        is_active=True,
                    )
                    db.add(user)
                    db.commit()
                    db.refresh(user)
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
    )
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=COOKIE_MAX_AGE,
    )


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
def me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(current_user)
