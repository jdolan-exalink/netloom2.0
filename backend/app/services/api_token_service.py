"""Personal API tokens (``nlt_...``): a bearer alternative to the dashboard session cookie."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.api_token import ApiToken
from app.models.user import User

TOKEN_PREFIX = "nlt_"
PREFIX_LEN = len(TOKEN_PREFIX) + 8  # "nlt_" + 8 chars: enough to recognise it, useless to guess it
LAST_USED_RESOLUTION = timedelta(minutes=1)  # don't write to the DB on every request


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def looks_like_token(value: str | None) -> bool:
    return bool(value) and value.startswith(TOKEN_PREFIX)


def bearer_from_header(authorization: str | None) -> str | None:
    """The ``nlt_`` token of an ``Authorization: Bearer`` header, or None."""
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not looks_like_token(value):
        return None
    return value


def status_of(token: ApiToken, now: datetime | None = None) -> str:
    now = now or _now()
    if token.revoked_at:
        return "revoked"
    if token.expires_at and token.expires_at <= now:
        return "expired"
    return "active"


def to_dict(token: ApiToken) -> dict:
    return {
        "id": token.id,
        "name": token.name,
        "prefix": token.prefix,
        "created_at": token.created_at,
        "last_used_at": token.last_used_at,
        "expires_at": token.expires_at,
        "revoked_at": token.revoked_at,
        "status": status_of(token),
    }


def create_token(db: Session, user_id: int, name: str, expires_in_days: int | None) -> tuple[ApiToken, str]:
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(
        user_id=user_id,
        name=name,
        prefix=raw[:PREFIX_LEN],
        token_hash=hash_token(raw),
        expires_at=_now() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    db.add(token)
    db.commit()
    db.refresh(token)
    return token, raw


def revoke_token(db: Session, token: ApiToken) -> None:
    if not token.revoked_at:
        token.revoked_at = _now()
        db.commit()


def authenticate(db: Session, raw: str) -> User | None:
    """The owner of a valid (not revoked, not expired) token, or None. Touches last_used_at."""
    token = db.query(ApiToken).filter(ApiToken.token_hash == hash_token(raw)).first()
    if token is None or status_of(token) != "active":
        return None
    user = db.get(User, token.user_id)
    if user is None:
        return None
    now = _now()
    if token.last_used_at is None or now - token.last_used_at >= LAST_USED_RESOLUTION:
        token.last_used_at = now
        db.commit()
    return user
