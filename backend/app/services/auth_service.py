from datetime import datetime, timedelta, timezone
import hashlib
import secrets

from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy.orm import Session

from app.config import settings
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.refresh_token import RefreshToken
from app.utils.ip_utils import get_server_ip
from app.utils.wg_keygen import safe_generate_keypair

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

ALGORITHM = "HS256"


# Stored as password_hash for accounts that sign in only through AD. It is not
# a valid hash, so no password ever matches it.
NO_LOCAL_PASSWORD = "!no-local-password"


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed or hashed.startswith("!"):
        return False
    try:
        return pwd_context.verify(plain, hashed)
    except (ValueError, TypeError):
        return False


def lock_blank_ad_passwords(db: Session) -> int:
    """Older versions gave AD-provisioned users the hash of an empty password.

    Replace it with NO_LOCAL_PASSWORD so the local fallback can never accept an
    empty password for them. Users that set a real local password keep it.
    """
    from app.models.user import User

    changed = 0
    for user in db.query(User).filter(User.auth_source == "ad").all():
        if user.password_hash.startswith("!"):
            continue
        try:
            blank = pwd_context.verify("", user.password_hash)
        except (ValueError, TypeError):
            blank = False
        if blank:
            user.password_hash = NO_LOCAL_PASSWORD
            changed += 1
    if changed:
        db.commit()
    return changed


# Tokens say which API they are for, so a device's client token never opens the
# admin dashboard and a dashboard session never acts as a device.
DASHBOARD = "netloom-dashboard"
CLIENT = "netloom-client"

# Values from .env.example and the old defaults: a JWT signed with these can be forged.
KNOWN_DEFAULT_SECRETS = {"change-me-to-a-random-string", "change-me", "secret", ""}


def insecure_secret_reason(secret: str) -> str | None:
    if secret in KNOWN_DEFAULT_SECRETS:
        return "NETLOOM_SECRET_KEY still has the example value"
    if len(secret) < 32:
        return "NETLOOM_SECRET_KEY must be at least 32 characters"
    return None


def create_access_token(user_id: int, audience: str = DASHBOARD, device_key: str | None = None) -> str:
    """``device_key``: client sessions remember the public key the device presented (``dk``)."""
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {"sub": str(user_id), "exp": expire, "iat": now.timestamp(), "aud": audience}
    if device_key:
        payload["dk"] = device_key
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str, audience: str) -> dict | None:
    """The token's claims if its signature, audience and expiry are valid, else None."""
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM], audience=audience)
        int(payload["sub"])
        return payload
    except (JWTError, KeyError, TypeError, ValueError):
        return None


def verify_token(token: str, audience: str) -> int | None:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM], audience=audience)
        user_id = payload.get("sub")
        if user_id is None:
            return None
        return int(user_id)
    except JWTError:
        return None


def decode_token(token: str, audience: str) -> dict | None:
    """The token's claims if its signature, audience and expiry are valid, else None."""
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM], audience=audience)
        int(payload["sub"])
        return payload
    except (JWTError, KeyError, TypeError, ValueError):
        return None


def token_predates_revocation(user: User, payload: dict) -> bool:
    """True if ``payload`` was issued before the user's sessions were revoked
    (``revoke_all_user_tokens``: password change or reset, deactivation...). ``iat`` carries
    microseconds, so a token issued right after the revocation is not refused. Tokens from
    before ``iat`` was added count as issued at 0."""
    cutoff = user.sessions_revoked_at
    if cutoff is None:
        return False
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    try:
        issued = float(payload.get("iat") or 0)
    except (TypeError, ValueError):
        issued = 0.0
    return issued < cutoff.timestamp()


def client_user_for_token(db: Session, token: str) -> User | None:
    """The active user behind a client access token, or None (invalid, expired, revoked)."""
    payload = decode_token(token, CLIENT)
    if payload is None:
        return None
    user = db.query(User).filter(User.id == int(payload["sub"]), User.is_active == True).first()  # noqa: E712
    if user is None or token_predates_revocation(user, payload):
        return None
    return user


def generate_refresh_token() -> str:
    """Generate a secure random refresh token."""
    return secrets.token_urlsafe(64)


def hash_refresh_token(token: str) -> str:
    """Hash a refresh token for storage."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_refresh_token(
    db: Session,
    user_id: int,
    user_agent: str | None = None,
    ip_address: str | None = None,
    audience: str = DASHBOARD,
    device_key: str | None = None,
) -> str:
    """Create a new refresh token and store it in the database."""
    raw_token = generate_refresh_token()
    token_hash = hash_refresh_token(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)

    refresh_token = RefreshToken(
        user_id=user_id,
        token_hash=token_hash,
        expires_at=expires_at,
        user_agent=user_agent,
        ip_address=ip_address,
        audience=audience,
        device_key=device_key,
    )
    db.add(refresh_token)
    db.commit()
    return raw_token


def verify_refresh_token(db: Session, token: str, audience: str = DASHBOARD) -> RefreshToken | None:
    """Verify a refresh token issued for `audience` and return the database record."""
    token_hash = hash_refresh_token(token)
    refresh_token = (
        db.query(RefreshToken)
        .filter(
            RefreshToken.token_hash == token_hash,
            RefreshToken.audience == audience,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > datetime.now(timezone.utc),
        )
        .first()
    )
    return refresh_token


def revoke_refresh_token(db: Session, token: str) -> bool:
    """Revoke a specific refresh token."""
    token_hash = hash_refresh_token(token)
    refresh_token = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == token_hash)
        .first()
    )
    if refresh_token:
        refresh_token.revoked_at = datetime.now(timezone.utc)
        db.commit()
        return True
    return False


def revoke_all_user_tokens(db: Session, user_id: int) -> int:
    """Revoke all refresh tokens for a user (session invalidation)."""
    count = (
        db.query(RefreshToken)
        .filter(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .update({"revoked_at": datetime.now(timezone.utc)})
    )
    # Client access tokens issued before now stop working too (checked on every client call
    # and by the events socket); dashboard cookies are not affected.
    db.query(User).filter(User.id == user_id).update(
        {"sessions_revoked_at": datetime.now(timezone.utc)}, synchronize_session="fetch")
    from app.services import client_events
    client_events.emit(db, client_events.SESSION_REVOKED, user_id, reason="sessions_revoked")
    db.commit()
    return count


def cleanup_expired_tokens(db: Session) -> int:
    """Remove expired refresh tokens from the database."""
    count = (
        db.query(RefreshToken)
        .filter(RefreshToken.expires_at < datetime.now(timezone.utc))
        .delete()
    )
    db.commit()
    return count


def authenticate_user(db: Session, username: str, password: str) -> User | None:
    # Normalize: strip DOMAIN\ prefix and lowercase
    if "\\" in username:
        username = username.split("\\", 1)[1]
    username = username.lower()
    
    user = db.query(User).filter(User.username == username).first()
    if not user:
        return None
    if not user.is_active:
        return None
    if not verify_password(password, user.password_hash):
        # Track failed login
        user.failed_login_count += 1
        user.last_failed_login_at = datetime.now(timezone.utc)
        db.commit()
        return None
    
    # Reset failed login count on successful login
    user.failed_login_count = 0
    user.last_failed_login_at = None
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return user


def create_server_config(db: Session) -> None:
    """Auto-initialize server config on first run if not already present."""
    existing = db.query(ServerConfig).first()
    if existing:
        return

    private_key, public_key = safe_generate_keypair()
    server_address = get_server_ip(settings.subnet)
    interface = settings.wg_interface

    # iptables rules are now managed in entrypoint.sh for Docker compatibility
    # PostUp/PostDown are left empty to avoid hardcoded eth0 references
    post_up = ""
    post_down = ""

    cfg = ServerConfig(
        interface_name=interface,
        private_key=private_key,
        public_key=public_key,
        listen_port=settings.server_port,
        address=server_address,
        endpoint=settings.server_endpoint,
        post_up=post_up,
        post_down=post_down,
    )
    db.add(cfg)
    db.commit()


def create_admin_user(db: Session) -> None:
    existing = db.query(User).filter(User.username == "admin").first()
    if existing:
        return
    user = User(
        username="admin",
        password_hash=hash_password(settings.admin_password),
        must_change_password=True,
        is_admin=True,
        is_superadmin=True,  # the bootstrap account administers the whole installation
    )
    db.add(user)
    db.commit()


def create_vpn_server_peer(db: Session) -> None:
    """Create a system peer representing the VPN server itself.
    This peer cannot be deleted and is used for permission management."""
    from app.models.peer import Peer
    
    existing = db.query(Peer).filter(Peer.name == "VPN Server", Peer.is_system == True).first()
    if existing:
        return
    
    # Generate a dummy keypair (not used for actual WireGuard connections)
    private_key, public_key = safe_generate_keypair()
    
    # Assign the server's own IP from the subnet
    server_ip = get_server_ip(settings.subnet)
    
    peer = Peer(
        name="VPN Server",
        peer_type="server",
        device_type="server",
        private_key=private_key,
        public_key=public_key,
        assigned_ip=server_ip,
        tunnel_mode="split",
        persistent_keepalive=0,
        is_enabled=True,
        is_system=True,  # Mark as system peer - cannot be deleted
    )
    db.add(peer)
    db.commit()


OIDC_STATE = "netloom-oidc-state"


def sign_state(data: dict, minutes: int = 10) -> str:
    """Short-lived signed blob for the SSO round trip (state, nonce, PKCE verifier)."""
    payload = {"d": data, "aud": OIDC_STATE, "exp": datetime.now(timezone.utc) + timedelta(minutes=minutes)}
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def read_state(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM], audience=OIDC_STATE)["d"]
    except Exception:  # noqa: BLE001
        return None
