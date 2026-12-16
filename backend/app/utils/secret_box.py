"""Symmetric encryption for credentials stored in the database.

Each purpose (router SSH secrets, the AD bind password) gets its own key, derived
from NETLOOM_SECRET_KEY with SHA-256. Changing that key makes stored credentials
unreadable: they must be entered again.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class SecretUnavailable(RuntimeError):
    pass


ROUTER = "netloom-router-credentials"
AD_BIND = "netloom-ad-bind-password"
TOTP = "netloom-totp-secret"
OIDC = "netloom-oidc-client-secret"
MDM = "netloom-mdm-edr-credentials"
SMTP = "netloom-smtp-password"
SIEM = "netloom-siem-credentials"


def _fernet(purpose: str = ROUTER) -> Fernet:
    digest = hashlib.sha256(f"{purpose}:{settings.secret_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(plain: str, purpose: str = ROUTER) -> str:
    return _fernet(purpose).encrypt(plain.encode()).decode()


def decrypt(token: str | None, purpose: str = ROUTER) -> str:
    if not token:
        raise SecretUnavailable("No hay credencial guardada para este router")
    try:
        return _fernet(purpose).decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecretUnavailable(
            "No se pudo leer la credencial guardada (¿cambió NETLOOM_SECRET_KEY?). Volvé a cargarla."
        ) from exc
