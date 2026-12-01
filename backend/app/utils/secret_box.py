"""Symmetric encryption for credentials stored in the database (router SSH secrets).

The key derives from NETLOOM_SECRET_KEY. Changing that key makes stored router
credentials unreadable: they must be entered again.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


class SecretUnavailable(RuntimeError):
    pass


def _fernet() -> Fernet:
    digest = hashlib.sha256(f"netloom-router-credentials:{settings.secret_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str | None) -> str:
    if not token:
        raise SecretUnavailable("No hay credencial guardada para este router")
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise SecretUnavailable(
            "No se pudo leer la credencial guardada (¿cambió NETLOOM_SECRET_KEY?). Volvé a cargarla."
        ) from exc
