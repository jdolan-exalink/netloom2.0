import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.services.dns_service import dns_for, domain_of
from app.database import get_db
from pydantic import BaseModel, Field

from app.models.user import User
from app.models.device import Device
from app.models.peer import Peer
from app.models.network import Network
from app.models.config_revision import ConfigRevision
from app.models.refresh_token import RefreshToken
from app.schemas.client import (
    ClientLoginRequest,
    ClientLoginResponse,
    ClientRefreshRequest,
    FullConfigResponse,
    WireGuardServerConfig,
    WireGuardPeerConfig,
    WireGuardInterfaceConfig,
    DeltaConfigResponse,
    ConfigChange,
    ConfigVersionResponse,
    ClientStatusRequest,
)
from app.schemas.device import DeviceRegisterRequest, DeviceRegisterResponse
from app.services.auth_service import (
    CLIENT,
    NO_LOCAL_PASSWORD,
    authenticate_user,
    create_access_token,
    create_refresh_token,
    verify_refresh_token,
    decode_token,
    revoke_refresh_token,
    client_user_for_token,
)
from app.services import approval_service
from app.services.audit_service import log as audit_log
from app.services.connection_log_service import log_connection
from app.services import ad_service, ad_mapping_service
from app.models.server_config import ServerConfig

from app.schemas.mesh import MeshCandidatesRequest, MeshStatusRequest
from app.schemas.enrollment import ClientEnrollRequest
from app.schemas.client import ClientRotateKeyRequest

router = APIRouter(prefix="/api/v1/client", tags=["client-sync"])

# Seconds since last_seen_at before a peer is considered disconnected
_ACTIVE_CONNECTION_TTL_SECONDS = 30

_bearer = HTTPBearer(auto_error=False)


def _detect_os(user_agent: str | None) -> tuple[str, str]:
    """
    Detect OS type and friendly name from User-Agent string.
    Returns (os_type, device_name_prefix).
    os_type: 'windows' | 'macos' | 'linux' | 'android' | 'ios' | 'unknown'
    """
    if not user_agent:
        return "unknown", "unknown"
    ua = user_agent.lower()
    if "windows" in ua:
        return "windows", "windows"
    if "darwin" in ua or "mac os" in ua or "macos" in ua:
        return "macos", "mac"
    if "android" in ua:
        return "android", "android"
    if "iphone" in ua or "ipad" in ua or "ios" in ua:
        return "ios", "ios"
    if "linux" in ua:
        return "linux", "linux"
    return "unknown", "unknown"


# Heartbeats closer than this to the previous one are not audited (see report_client_status).
HEARTBEAT_AUDIT_GAP = timedelta(minutes=5)

_CLIENT_VERSION_RE = re.compile(r"netloom/(\d+\.\d+\.\d+[\w.+-]*)", re.IGNORECASE)


def _client_version(user_agent: str | None) -> str | None:
    """Version of a NetLoom client from its User-Agent (``NETLoom/2.1.0 (Windows NT 10.0)``)."""
    m = _CLIENT_VERSION_RE.search(user_agent or "")
    return m.group(1)[:32] if m else None


def min_client_version() -> str:
    from app.version import MIN_CLIENT_VERSION
    return (settings.min_client_version or "").strip() or MIN_CLIENT_VERSION


def _get_current_client_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate client via Bearer token (not cookie).

    Leaves the public key the session was opened with in ``request.state.device_key``
    (device approval: only that key's session gets routes or rotates the key)."""
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not credentials:
        raise exc
    user = client_user_for_token(db, credentials.credentials)
    if not user:
        raise exc
    payload = decode_token(credentials.credentials, CLIENT) or {}
    request.state.device_key = payload.get("dk")
    return user


def _device_key(request: Request) -> str | None:
    return getattr(request.state, "device_key", None)


def _normalize_username(username: str) -> str:
    """Strip DOMAIN prefix and lowercase for consistent user matching."""
    if "\\" in username:
        username = username.split("\\", 1)[1]
    return username.lower()


def _extract_ad_domain(base_dn: str | None) -> str:
    """Extract domain from AD base_dn. E.g. DC=empresa,DC=local -> empresa.local"""
    if not base_dn:
        return "ad"
    parts = []
    for part in base_dn.split(","):
        part = part.strip()
        if part.upper().startswith("DC="):
            parts.append(part[3:])
    return ".".join(parts) if parts else "ad"


def _get_or_create_peer(
    db: Session,
    user: User,
    request: Request | None = None,
) -> Peer:
    """
    Return the active Peer for the user.
    If it doesn't exist yet, auto-create it using username@source naming:
      - Local users: username@local
      - AD users: username@domain (domain extracted from ad_base_dn)
    The peer is identified by user_id - always the same peer for the same user.
    """
    from app.services.peer_service import create_roadwarrior
    from app.schemas.peer import RoadWarriorCreate

    # Find existing active peer for this user (no OS in name)
    peer = (
        db.query(Peer)
        .filter(
            Peer.user_id == user.id,
            approval_service.live_device_filter(),
            Peer.peer_type == "roadwarrior",
        )
        .order_by(Peer.id)
        .first()
    )

    if peer:
        # Update OS if we can detect it from User-Agent
        if request:
            os_type, _ = _detect_os(request.headers.get("user-agent"))
            if os_type != "unknown" and peer.os != os_type:
                peer.os = os_type
                db.commit()
        return peer

    # Determine peer name based on auth source
    if user.auth_source == "ad":
        cfg = db.query(ServerConfig).first()
        domain = _extract_ad_domain(cfg.ad_base_dn if cfg else None)
        peer_name = f"{user.username}@{domain}"
    else:
        peer_name = f"{user.username}@local"

    # Detect OS from User-Agent if available
    os_type = "unknown"
    if request:
        os_type, _ = _detect_os(request.headers.get("user-agent"))
    
    device_type_map = {
        "windows": "laptop",
        "macos": "laptop",
        "linux": "laptop",
        "android": "android",
        "ios": "ios",
    }
    
    peer_data = RoadWarriorCreate(
        name=peer_name,
        device_type=device_type_map.get(os_type, "user"),
        tunnel_mode="split",
        persistent_keepalive=25,
    )
    peer = create_roadwarrior(db, peer_data, created_by=user.id, owner_user_id=user.id)

    # Link peer to user and set OS
    peer.user_id = user.id
    peer.os = os_type if os_type != "unknown" else None
    pending = approval_service.approval_required(db)
    if pending:
        approval_service.mark_new_pending(db, peer)
    db.commit()
    db.refresh(peer)
    if pending:
        from app.services import wg_service
        wg_service.apply_config(db)  # it was added to WireGuard when it was created

    audit_log(
        db,
        "client.auto_provision",
        user_id=user.id,
        target_type="peer",
        target_id=peer.id,
        details={"peer_name": peer_name},
    )

    return peer


@router.post("/login", response_model=ClientLoginResponse)
def client_login(
    body: ClientLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Authenticate client and return tokens.
    Supports local and AD authentication.
    Auto-provisions a WireGuard Peer on first login:
      - Local users: username@local
      - AD users: username@domain
    Reuses existing peer if user already has one.
    """
    cfg = db.query(ServerConfig).first()
    ad_enabled = cfg.ad_enabled if cfg else False
    auth_method = body.auth_method or "auto"

    # Normalize username: strip DOMAIN\ prefix and lowercase
    normalized_username = _normalize_username(body.username)

    user = None
    auth_source = "local"

    use_ad = ad_enabled and auth_method in ("auto", "ad")
    use_local = not ad_enabled or auth_method in ("local", "auto")

    if use_ad:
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
                
                # Use canonical AD username (sAMAccountName) if available, otherwise normalized
                canonical_username = ad_result.get("username", normalized_username).lower()
                # Also strip DOMAIN\ just in case AD returned it with prefix
                canonical_username = _normalize_username(canonical_username)
                
                user = db.query(User).filter(
                    User.username == canonical_username
                ).first()
                if not user:
                    # Also try with the original normalized username (fallback)
                    user = db.query(User).filter(
                        User.username == normalized_username
                    ).first()
                if not user:
                    from app.services.auth_service import hash_password
                    user = User(
                        username=canonical_username,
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
                from app.models.user_group import UserGroup
                from app.services.sync_service import clear_default_user_peer_groups
                clear_default_user_peer_groups(db, user.id)
                db.query(UserGroup).filter(UserGroup.user_id == user.id).delete()
                # Existing people keep their organization; only its groups are synced.
                for group_id in {group.id for group in netloom_groups if group.org_id == user.org_id}:
                    db.add(UserGroup(user_id=user.id, group_id=group_id))
                db.commit()
                from app.services.sync_service import apply_permission_changes
                apply_permission_changes(db)
        except ad_service.ADAuthenticationError:
            if auth_method == "ad":
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid AD credentials",
                )
            use_local = True

    if use_local and not user:
        user = authenticate_user(db, normalized_username, body.password)
        if user:
            auth_source = "local"
            user.last_login_at = datetime.now(timezone.utc)
            user.auth_source = "local"
            db.commit()

    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    return _complete_client_login(db, user, request, response, body.public_key, auth_source)


def _complete_client_login(
    db: Session,
    user: User,
    request: Request,
    response: Response,
    public_key: str | None,
    method: str,
) -> ClientLoginResponse:
    """Everything after the person is identified (password, AD or SSO): the single-session check,
    device approval, the device itself and a session bound to the device's key."""
    # Active presence is tracked independently from downloads and application ACKs.
    existing_peer = (
        db.query(Peer)
        .filter(
            Peer.user_id == user.id,
            approval_service.live_device_filter(),
            Peer.peer_type == "roadwarrior",
        )
        .order_by(Peer.id)
        .first()
    )
    from app.services import session_expiry_service
    cfg = db.query(ServerConfig).first()
    # A device whose session expired signs in again even while its app still sends heartbeats.
    if existing_peer and existing_peer.last_seen_at and not session_expiry_service.due(cfg, existing_peer):
        last_seen = existing_peer.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - last_seen).total_seconds()
        if age < _ACTIVE_CONNECTION_TTL_SECONDS:
            log_connection(
                db,
                event_type="login_blocked",
                message=f"Login attempt rejected: user '{user.username}' already has an active connection",
                peer_id=existing_peer.id,
                peer_name=existing_peer.name,
                severity="warning",
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="User already has an active connection",
            )

    approval = approval_service.approval_required(db)
    if approval:
        # Device approval binds the session to a device-generated key: without one there is
        # nothing to approve, and the server's own key would be handed to any password holder.
        if not public_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este servidor exige aprobación de equipos: el cliente tiene que generar su clave (public_key). Actualizá el cliente.",
            )
        try:  # before anything is created: a bad or taken key leaves no device behind
            approval_service.check_login_key(db, public_key, existing_peer.id if existing_peer else None)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # Auto-provision peer if needed (uses username only, no OS)
    peer = _get_or_create_peer(db, user, request)
    if public_key:
        if approval:
            try:
                approval_service.request_key(db, peer, public_key)
            except approval_service.KeyRequestPending as e:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
        else:
            _adopt_or_400(db, peer, public_key)
    device_key = public_key.strip() if public_key else None
    if session_expiry_service.renews(db, peer, device_key):
        session_expiry_service.start(db, peer)  # a real sign-in: the device's session starts now

    access_token = create_access_token(user.id, CLIENT, device_key=device_key)
    refresh_token_str = create_refresh_token(
        db,
        user.id,
        user_agent=request.headers.get("user-agent"),
        audience=CLIENT,
        device_key=device_key,
    )

    response.set_cookie(
        key="client_access_token",
        value=access_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=60 * settings.access_token_expire_minutes,
    )

    audit_log(
        db,
        "client.login",
        user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"method": method},
    )

    return ClientLoginResponse(
        access_token=access_token,
        refresh_token=refresh_token_str,
        expires_in=60 * settings.access_token_expire_minutes,
        device_id=peer.id,
        requires_registration=False,
        approval_status=approval_service.session_status(db, peer, device_key),
        session_expires_at=session_expiry_service.expires_at_utc(cfg, peer),
    )



# ── Single sign-on from the app (brokered by the hub) ─────────────────────────────

class ClientSsoStart(BaseModel):
    public_key: str | None = Field(None, max_length=64)  # bound to the session, like /login
    os: str | None = Field(None, max_length=20)


class ClientSsoPoll(BaseModel):
    login_id: str = Field(..., max_length=64)
    secret: str = Field(..., max_length=128)


@router.post("/sso/start")
def client_sso_start(body: ClientSsoStart, request: Request, db: Session = Depends(get_db)):
    """Start an SSO sign-in: show ``user_code``, open ``browser_url`` in the system browser, then
    poll /sso/poll with ``login_id`` and ``secret`` (never put the secret in the browser)."""
    from app.services import client_sso_service

    cfg = db.query(ServerConfig).first()
    if not client_sso_service.sso_available(cfg):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO no configurado")
    if approval_service.approval_required(db) and not body.public_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Este servidor exige aprobación de equipos: el cliente tiene que generar su clave (public_key). Actualizá el cliente.",
        )
    if body.public_key:
        from app.utils.wg_keygen import is_valid_public_key
        if not is_valid_public_key(body.public_key.strip()):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Clave pública de WireGuard inválida")
    row, secret, user_code = client_sso_service.start(
        db, cfg, body.public_key.strip() if body.public_key else None, body.os,
        request.client.host if request.client else None,
    )
    return {
        "login_id": row.id,
        "secret": secret,
        "user_code": user_code,
        "browser_url": client_sso_service.browser_url(cfg, row.id),
        "poll_interval": client_sso_service.POLL_INTERVAL,
        "expires_in": int(client_sso_service.TTL.total_seconds()),
    }


@router.post("/sso/poll", response_model=ClientLoginResponse)
def client_sso_poll(body: ClientSsoPoll, request: Request, response: Response, db: Session = Depends(get_db)):
    """202 while the person is still in the browser; the session (like /login) once it is done."""
    from fastapi.responses import JSONResponse

    from app.services import client_sso_service

    try:
        row = client_sso_service.claim(db, body.login_id, body.secret)
    except client_sso_service.SsoError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    if row is None:
        return JSONResponse({"status": "pending"}, status_code=status.HTTP_202_ACCEPTED)
    user = db.query(User).filter(User.id == row.user_id, User.is_active == True).first()  # noqa: E712
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=client_sso_service.NO_ACCESS)
    try:
        result = _complete_client_login(db, user, request, response, row.public_key, "oidc")
    except HTTPException as e:
        if e.status_code == status.HTTP_409_CONFLICT:
            client_sso_service.release(db, row)  # another device is connected: the app may retry
        else:
            client_sso_service.fail(db, row, str(e.detail))
        raise
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    audit_log(db, "client.sso_login", user_id=user.id, target_type="user", target_id=user.id)
    return result


def _adopt_or_400(db: Session, peer: Peer, public_key: str) -> None:
    from app.services.peer_service import adopt_client_key

    try:
        adopt_client_key(db, peer, public_key)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/rotate-key")
def rotate_key(body: ClientRotateKeyRequest, request: Request, user: User = Depends(_get_current_client_user),
               db: Session = Depends(get_db)):
    """The device made a new key pair: swap its public key on the hub. The old key stops working at once.

    Returns a new access token bound to the new key; the session's refresh tokens follow it.
    With device approval on, only the session opened with the device's approved key may rotate."""
    peer = (
        db.query(Peer)
        .filter(Peer.user_id == user.id, approval_service.live_device_filter(), Peer.peer_type == "roadwarrior")
        .order_by(Peer.id)
        .first()
    )
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active device for this session")
    old_key = _device_key(request)
    if approval_service.approval_required(db) and not approval_service.bound(peer, old_key):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Solo el equipo aprobado puede cambiar su clave")
    _adopt_or_400(db, peer, body.public_key)
    if old_key:
        db.query(RefreshToken).filter(RefreshToken.user_id == user.id, RefreshToken.device_key == old_key).update(
            {"device_key": peer.public_key}, synchronize_session=False)
        db.commit()
    audit_log(db, "client.rotate_key", user_id=user.id, target_type="peer", target_id=peer.id)
    return {"peer_id": peer.id, "public_key": peer.public_key, "key_rotated_at": peer.key_rotated_at,
            "access_token": create_access_token(user.id, CLIENT, device_key=peer.public_key)}


@router.post("/enroll", response_model=ClientLoginResponse, status_code=status.HTTP_201_CREATED)
def client_enroll(body: ClientEnrollRequest, request: Request, db: Session = Depends(get_db)):
    """Join with an enrollment key: creates a machine identity and its device, returns a session.

    The machine keeps the refresh token and renews with /refresh from then on; the key
    is not needed again (a single-use key is spent here).
    """
    from app.services import enrollment_service

    os_type = body.os or _detect_os(request.headers.get("user-agent"))[0]
    if approval_service.approval_required(db):
        # Same rule as login: sessions are bound to a device-generated key. Checked before the
        # key is spent, so a bad request does not burn a single-use enrollment key.
        if not body.public_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este servidor exige aprobación de equipos: el agente tiene que generar su clave (public_key).",
            )
        try:
            approval_service.check_login_key(db, body.public_key, None)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    try:
        user, peer = enrollment_service.consume(db, body.key, body.hostname, None if os_type == "unknown" else os_type)
    except enrollment_service.EnrollmentError as e:
        log_connection(db, event_type="enroll_failed", message=f"Enrollment rejected for '{body.hostname}': {e}",
                       severity="warning")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))
    if body.public_key:
        _adopt_or_400(db, peer, body.public_key)
    audit_log(db, "client.enroll", user_id=user.id, target_type="peer", target_id=peer.id,
              details={"hostname": body.hostname, "peer_name": peer.name})
    device_key = body.public_key.strip() if body.public_key else None
    return ClientLoginResponse(
        access_token=create_access_token(user.id, CLIENT, device_key=device_key),
        refresh_token=create_refresh_token(db, user.id, user_agent=request.headers.get("user-agent"), audience=CLIENT,
                                           device_key=device_key),
        expires_in=60 * settings.access_token_expire_minutes,
        device_id=peer.id,
        requires_registration=False,
        approval_status=approval_service.session_status(db, peer, device_key),
    )


@router.post("/refresh", response_model=ClientLoginResponse)
def client_refresh(body: ClientRefreshRequest, request: Request, db: Session = Depends(get_db)):
    """Swap a refresh token for a new access token (and a new refresh token).

    Agents renew their session here instead of logging in again, so the
    single-session check never refuses a device that is already connected.
    """
    record = verify_refresh_token(db, body.refresh_token, CLIENT)
    exc = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token")
    if not record:
        raise exc
    user = db.query(User).filter(User.id == record.user_id, User.is_active == True).first()  # noqa: E712
    if not user:
        raise exc
    revoke_refresh_token(db, body.refresh_token)
    peer = (
        db.query(Peer)
        .filter(Peer.user_id == user.id, approval_service.live_device_filter(), Peer.peer_type == "roadwarrior")
        .order_by(Peer.id)
        .first()
    )
    from app.services import session_expiry_service
    cfg = db.query(ServerConfig).first()
    if peer is not None and session_expiry_service.due(cfg, peer):
        # Session expiry: refreshing never extends the session; only a real sign-in does. The
        # 401 is the one apps already handle by going back to their login screen.
        session_expiry_service.refresh(db, [peer])
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device session expired: sign in again")
    return ClientLoginResponse(
        access_token=create_access_token(user.id, CLIENT, device_key=record.device_key),
        refresh_token=create_refresh_token(db, user.id, user_agent=request.headers.get("user-agent"), audience=CLIENT,
                                           device_key=record.device_key),
        expires_in=60 * settings.access_token_expire_minutes,
        device_id=peer.id if peer else None,
        requires_registration=False,
        approval_status=approval_service.session_status(db, peer, record.device_key) if peer else "approved",
        session_expires_at=session_expiry_service.expires_at_utc(cfg, peer) if peer else None,
    )


@router.get("/config", response_model=FullConfigResponse)
def get_full_config(
    request: Request,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    """
    Get full WireGuard configuration for the authenticated client.
    peer_id is inferred from the token — no need to pass it manually.
    """
    from app.models.server_config import ServerConfig
    server_cfg = db.query(ServerConfig).first()
    if not server_cfg:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Server not configured")

    # Get or auto-provision the peer for this user
    peer = _get_or_create_peer(db, user, request)
    from app.services import session_expiry_service
    session_expiry_service.refresh(db, [peer])  # the clock may have run out since the last tick

    from app.services.sync_service import refresh_revisions
    refresh_revisions(db)

    # Download timestamps never serve as application acknowledgement.
    peer.last_config_downloaded_at = datetime.now(timezone.utc)
    db.commit()

    # Get allowed IPs from policy compiler (includes VPN subnet + branch routes)
    from app.services.policy_compiler import compile_client_allowed_ips
    # Routes and key material only for an approved device; with device approval on, only for the
    # session opened with its approved key (another computer, or a request under review, gets none).
    device_key = _device_key(request)
    approval_status = approval_service.session_status(db, peer, device_key)
    entitled = _entitled(db, peer, request)
    from app.services.policy_compiler import domain_access
    # Compiled once and shared by the routes and the DNS of domain destinations.
    domains = domain_access(db, peer)
    allowed_ips = compile_client_allowed_ips(db, peer.id, access=domains) if entitled else []
    revision = peer.config_revision
    # Peers of an extra overlay talk to its interface (own key, endpoint and port).
    from app.services.overlay_service import server_view
    server_cfg = server_view(db, peer, server_cfg)

    from app.services.dns_service import routes_for
    from app.services import posture_service
    # The real settings, not the overlay view built above.
    real_cfg = db.query(ServerConfig).first()
    cut_off = session_expiry_service.expired(real_cfg, peer)
    posture = {"status": peer.posture_status,
               "quarantined": posture_service.quarantined(real_cfg, peer),
               "failures": posture_service.failures_of(peer),
               # What the app reports in posture.processes (checks of its organization, its platform).
               "processes": posture_service.processes_to_report(db, peer)}

    return FullConfigResponse(
        approval_status=approval_status,
        posture=posture,
        session_expired=cut_off,
        session_expires_at=session_expiry_service.expires_at_utc(real_cfg, peer),
        revision=revision,
        # An expired session reaches nothing, not even the hub's DNS: leave the system resolver alone.
        dns_routes=[] if cut_off else routes_for(db, peer, access=domains),
        server=WireGuardServerConfig(
            public_key=server_cfg.public_key,
            endpoint=server_cfg.endpoint,
            listen_port=server_cfg.listen_port,
            preshared_key=peer.preshared_key if entitled else None,  # what the hub uses
        ),
        interface=WireGuardInterfaceConfig(
            tunnel_address=peer.assigned_ip,
            allowed_ips=allowed_ips,
            dns=None if cut_off else dns_for(peer, server_cfg),
        ),
        peer=WireGuardPeerConfig(
            private_key=peer.private_key if entitled and peer.key_source != "client" else None,
            address=peer.assigned_ip,
            dns=None if cut_off else dns_for(peer, server_cfg),
            persistent_keepalive=peer.persistent_keepalive,
        ),
        metadata={
            "peer_id": peer.id,
            "peer_name": peer.name,
            "peer_type": peer.peer_type,
            # Internet gateway: this device forwards and masquerades full-tunnel traffic.
            "exit_node": server_cfg.exit_peer_id == peer.id,
            "dns_domain": domain_of(server_cfg) if server_cfg.dns_enabled else None,
            # Same value under the name some clients read.
            "vpn_domain": domain_of(server_cfg) if server_cfg.dns_enabled else None,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
    )


@router.get("/config/version", response_model=ConfigVersionResponse)
def get_config_version(
    request: Request,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    """Get current configuration revision number."""
    peer = _get_or_create_peer(db, user)
    from app.services import session_expiry_service
    session_expiry_service.refresh(db, [peer])
    from app.services.sync_service import refresh_revisions
    refresh_revisions(db)
    latest = db.query(ConfigRevision).filter(ConfigRevision.peer_id == peer.id).order_by(ConfigRevision.revision_number.desc()).first()
    return ConfigVersionResponse(current_revision=peer.config_revision, last_updated_at=latest.created_at if latest else None,
                                 approval_status=approval_service.session_status(db, peer, _device_key(request)),
                                 session_expired=session_expiry_service.expired(db.query(ServerConfig).first(), peer))


@router.get("/config/delta", response_model=DeltaConfigResponse)
def get_config_delta(
    client_revision: int = 0,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    """Get configuration changes since client's last known revision."""
    peer = _get_or_create_peer(db, user)
    from app.services.sync_service import refresh_revisions
    refresh_revisions(db)
    current_revision = peer.config_revision

    # No changes
    if client_revision >= current_revision:
        return DeltaConfigResponse(
            current_revision=current_revision,
            client_revision=client_revision,
            has_changes=False,
            changes=[],
        )
    
    # Get changes since client revision
    changes = (
        db.query(ConfigRevision)
        .filter(ConfigRevision.peer_id == peer.id, ConfigRevision.revision_number > client_revision)
        .order_by(ConfigRevision.revision_number.asc())
        .all()
    )
    
    change_list = [
        ConfigChange(
            revision=c.revision_number,
            change_type=c.change_type,
            data=json.loads(c.changes or "{}"),
        )
        for c in changes
    ]
    
    return DeltaConfigResponse(
        current_revision=current_revision,
        client_revision=client_revision,
        has_changes=True,
        changes=change_list,
    )


@router.post("/disconnect", status_code=status.HTTP_200_OK)
def report_client_disconnect(
    request: Request,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    """Mark the user's peer as disconnected so they can reconnect immediately."""
    peer = (
        db.query(Peer)
        .filter(
            Peer.user_id == user.id,
            approval_service.live_device_filter(),
            Peer.peer_type == "roadwarrior",
        )
        .order_by(Peer.id)
        .first()
    )
    if peer:
        # Clear the presence timestamp so the single-session check lets the next login in.
        peer.last_seen_at = None
        db.commit()

    log_connection(
        db,
        event_type="disconnect",
        message=f"User '{user.username}' disconnected",
        peer_id=peer.id if peer else None,
        peer_name=peer.name if peer else None,
        severity="info",
    )

    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


def _entitled(db: Session, peer: Peer, request: Request) -> bool:
    """Routes and key material only for an approved device; with device approval on, only for the
    session opened with its approved key (another computer, or a request under review, gets none)."""
    device_key = _device_key(request)
    return not approval_service.is_new_pending(peer) and (
        not approval_service.approval_required(db) or approval_service.bound(peer, device_key)
    )


def _psk_heartbeat(db: Session, peer: Peer, declares: bool, request: Request, user: User) -> None:
    """Post-quantum preshared key (docs/POST-QUANTUM.md), after the heartbeat's own commit.

    psk_capable follows what the app declares now (mesh keys need both ends to apply them); the
    hub key, once issued, stays: 2.1 apps apply server.preshared_key too. A new key is set on the
    hub first, with one `wg set`, and only then saved and announced, so the app never holds a key
    the hub does not use. Sites, routers and devices waiting for approval never get one.
    """
    from app.services import client_events, mesh_service, wg_service
    from app.services.sync_service import refresh_revisions

    eligible = (peer.peer_type == "roadwarrior" and not peer.is_system and peer.revoked_at is None
                and peer.is_enabled and _entitled(db, peer, request))
    if declares and not eligible:
        return
    flipped = peer.psk_capable != declares
    if declares and not peer.preshared_key:
        import base64
        import secrets
        psk = base64.b64encode(secrets.token_bytes(32)).decode()
        iface = peer.overlay.interface_name if getattr(peer, "overlay", None) else settings.wg_interface
        try:
            wg_service.set_peer_psk(iface, peer.public_key, psk)
        except Exception:  # noqa: BLE001  nothing saved: the next heartbeat tries again
            logging.getLogger(__name__).exception("Could not set the preshared key of peer %s", peer.id)
            return
        peer.preshared_key = psk
        peer.psk_capable = True
        db.commit()
        refresh_revisions(db)  # new revision: the app's config now carries the key
        audit_log(db, "peer.psk_enabled", user_id=user.id, target_type="peer", target_id=peer.id,
                  details={"reason": "app declared post-quantum (psk) support"},
                  ip_address=request.client.host if request.client else None)
    elif flipped:
        peer.psk_capable = declares
        db.commit()
    else:
        return
    if mesh_service.mesh_enabled(db):
        client_events.emit(db, client_events.MESH_CHANGED, None)  # both ends re-read /mesh together
        db.commit()


@router.post("/status", status_code=status.HTTP_200_OK)
def report_client_status(
    body: ClientStatusRequest,
    request: Request,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    """Report peer tunnel status (heartbeat)."""
    peer = db.query(Peer).filter(Peer.id == body.peer_id, Peer.user_id == user.id).first()
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    
    now = datetime.now(timezone.utc)
    previous_seen = peer.last_seen_at
    if previous_seen is not None and previous_seen.tzinfo is None:
        previous_seen = previous_seen.replace(tzinfo=timezone.utc)
    previous_applied = peer.applied_config_revision
    peer.last_seen_at = now
    version = _client_version(request.headers.get("user-agent"))
    if version and peer.client_version != version:
        peer.client_version = version
    if body.applied_revision is not None:
        if body.applied_revision < 0 or body.applied_revision > peer.config_revision:
            raise HTTPException(409, "Revisión aplicada inválida")
        if body.applied_revision and not db.query(ConfigRevision).filter(
            ConfigRevision.peer_id == peer.id, ConfigRevision.revision_number == body.applied_revision).first():
            raise HTTPException(409, "La revisión no pertenece a este peer")
        if peer.applied_config_revision is not None and body.applied_revision < peer.applied_config_revision:
            raise HTTPException(409, "La confirmación no puede retroceder")
        peer.applied_config_revision = body.applied_revision
        peer.last_config_applied_at = datetime.now(timezone.utc)
    from app.services import posture_service
    if body.posture is not None and body.posture.local_networks is not None:
        from app.services.posture_requirements import clean_reported_networks
        body.posture.local_networks = clean_reported_networks(body.posture.local_networks,
                                                              posture_service.tunnel_networks(db))
    evaluate_posture = body.posture is not None and posture_service.stage(peer, body.posture.model_dump())
    # The address the heartbeat comes from (location / network posture checks).
    moved = posture_service.note_public_ip(peer, request.client.host if request.client else None, "api",
                                           posture_service._utcnow(), posture_service.tunnel_networks(db))
    db.commit()
    if evaluate_posture or (moved and posture_service.source_matters(db, peer)):
        posture_service.refresh(db, [peer])
    from app.services import session_expiry_service
    session_expiry_service.refresh(db, [peer])
    session_expired = session_expiry_service.expired(db.query(ServerConfig).first(), peer)
    _psk_heartbeat(db, peer, "psk" in body.capabilities, request, user)
    # What the app must report in posture.processes (also in GET /config): picks up changes at once.
    posture_hint = {"processes": posture_service.processes_to_report(db, peer)}

    # A heartbeat every ~10 s must not write an audit row each time (~8,600 per device a
    # day): only state changes are audited — a status other than "connected", a newly
    # applied revision, or the first report after a silence (a new connection).
    if (
        body.tunnel_status == "connected"
        and peer.applied_config_revision == previous_applied
        and previous_seen is not None
        and now - previous_seen < HEARTBEAT_AUDIT_GAP
    ):
        return {"status": "ok", "timestamp": now.isoformat(), "session_expired": session_expired,
                "posture": posture_hint}

    audit_log(
        db,
        "client.status_report",
        user_id=user.id,
        target_type="peer",
        target_id=peer.id,
        details={
            "tunnel_status": body.tunnel_status,
            "bytes_sent": body.bytes_sent,
            "bytes_received": body.bytes_received,
        },
        ip_address=request.client.host if request.client else None,
    )
    
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat(), "session_expired": session_expired,
            "posture": posture_hint}


@router.get("/settings")
def get_client_settings(
    db: Session = Depends(get_db),
):
    """Get client-facing settings (no auth required for basic config)."""
    from app.models.server_config import ServerConfig
    cfg = db.query(ServerConfig).first()
    nat = {
        "stun_port": settings.stun_port if settings.stun_enabled else None,
        "relay_port": settings.relay_port if settings.relay_enabled and settings.tls_enabled else None,
        # The relay accepts `NLRELAY1 <token> <peer id>` and forwards to that device's own
        # interface (wg0 or its overlay). Older hubs lack the key: agents then send the token only.
        "relay_peer": bool(settings.relay_enabled and settings.tls_enabled),
    }
    from app.version import VERSION
    versions = {"server_version": VERSION, "min_client_version": min_client_version(),
                "events": "/api/v1/client/events"}  # WebSocket with real-time hints (client_events.py)
    from app.services import client_sso_service
    sso_on = client_sso_service.sso_available(cfg)
    versions["sso"] = {"enabled": sso_on, "label": (cfg.oidc_button_label or "SSO") if sso_on else None}
    if not cfg:
        return {"client_retry_enabled": False, **nat, **versions}
    return {"client_retry_enabled": cfg.client_retry_enabled, **nat, **versions}


def _agent_dir():
    """The agent ships next to the backend: /app/agent in the image, ../agent in the repo."""
    from pathlib import Path

    here = Path(__file__).resolve()
    for base in (here.parents[2], here.parents[3]):
        if (base / "agent" / "netloom_mesh_agent.py").is_file():
            return base / "agent"
    return None


def agent_script_path():
    d = _agent_dir()
    return d / "netloom_mesh_agent.py" if d else None


AGENT_PLATFORMS = ("linux", "windows", "macos")
INSTALLERS = {"windows": ("install-windows.ps1", "text/plain; charset=utf-8"),
              "macos": ("install-macos.sh", "text/x-shellscript; charset=utf-8")}


@router.get("/agent/install/{platform}", response_class=Response)
def download_agent_installer(platform: str):
    """Installer for Windows (PowerShell, Scheduled Task) or macOS (bash, launchd). Public: the
    enrollment key and pins are passed as arguments by the command the dashboard shows."""
    if platform not in INSTALLERS:
        raise HTTPException(status_code=404, detail="No installer for this platform")
    name, media = INSTALLERS[platform]
    d = _agent_dir()
    path = d / "install" / name if d else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Installer not bundled with this server")
    return Response(content=path.read_bytes(), media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/agent/{platform}", response_class=Response)
def download_agent(platform: str):
    """The reference agent (Python, standard library only) — the same file for every platform:
    full on Linux, hub only on Windows/macOS. Public: it holds no secrets."""
    if platform not in AGENT_PLATFORMS:
        raise HTTPException(status_code=404, detail="Unknown platform")
    path = agent_script_path()
    if path is None:
        raise HTTPException(status_code=404, detail="Agent not bundled with this server")
    filename = "netloom-agent" if platform == "linux" else "netloom-agent.py"
    return Response(
        content=path.read_bytes(),
        media_type="text/x-python",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Mesh (P2P) coordination ──────────────────────────────────────────────────
# See docs/superpowers/specs/2026-12-01-mesh-design.md. The agent reports its
# candidates, asks which devices it may reach directly, and reports link state.

def _own_peer(db: Session, user: User, peer_id: int) -> Peer:
    peer = db.query(Peer).filter(Peer.id == peer_id, Peer.user_id == user.id).first()
    if not peer:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Peer not found")
    return peer


@router.post("/mesh/candidates", status_code=status.HTTP_204_NO_CONTENT)
def report_mesh_candidates(
    body: MeshCandidatesRequest,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    from app.services import mesh_service

    peer = _own_peer(db, user, body.peer_id)
    mesh_service.report_candidates(db, peer, body.listen_port, body.local_endpoints, firewall=body.firewall,
                                   nat_type=body.nat_type)


@router.get("/mesh", response_model=None)
def get_mesh_peers(
    peer_id: int,
    request: Request,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    from app.schemas.mesh import MeshPeerOut, MeshResponse
    from app.services import mesh_service, wg_service

    peer = _own_peer(db, user, peer_id)
    peers = mesh_service.peers_for(db, peer, wg_service.get_peer_statuses())
    if not _entitled(db, peer, request):
        for p in peers:
            p.preshared_key = None  # key material only for the approved device (docs/POST-QUANTUM.md)
    return MeshResponse(
        enabled=mesh_service.mesh_enabled(db),
        peers=[MeshPeerOut(**p.__dict__) for p in peers],
    )


@router.post("/mesh/status", status_code=status.HTTP_204_NO_CONTENT)
def report_mesh_status(
    body: MeshStatusRequest,
    user: User = Depends(_get_current_client_user),
    db: Session = Depends(get_db),
):
    from app.services import mesh_service

    peer = _own_peer(db, user, body.peer_id)
    mesh_service.record_status(peer.id, body.direct, body.relayed)
