"""OpenID Connect sign-in for the dashboard (authorization code + PKCE).

The provider only proves who the person is: they must already be a NetLoom administrator,
found by the email the provider verified (or a subject linked before). Nobody is created.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass

import httpx
from jose import jwt

from app.models.server_config import ServerConfig
from app.utils import secret_box

_cache: dict[str, tuple[float, dict]] = {}
TTL = 3600


class OidcError(Exception):
    pass


@dataclass
class Flow:
    state: str
    nonce: str
    verifier: str
    url: str


def _get(url: str) -> dict:
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        r = httpx.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OidcError(f"No se pudo leer {url}: {e}") from e
    _cache[url] = (time.time(), data)
    return data


def discovery(issuer: str) -> dict:
    return _get(issuer.rstrip("/") + "/.well-known/openid-configuration")


def configured(cfg: ServerConfig | None) -> bool:
    return bool(cfg and cfg.oidc_enabled and cfg.oidc_issuer and cfg.oidc_client_id)


def begin(cfg: ServerConfig, redirect_uri: str, state: str | None = None, nonce: str | None = None,
          verifier: str | None = None) -> Flow:
    """The provider's sign-in URL. ``state``/``nonce``/``verifier`` default to fresh random values
    (the app's brokered login brings its own, stored with the login)."""
    meta = discovery(cfg.oidc_issuer)
    state = state or secrets.token_urlsafe(24)
    nonce = nonce or secrets.token_urlsafe(24)
    verifier = verifier or secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = httpx.QueryParams({
        "response_type": "code", "client_id": cfg.oidc_client_id, "redirect_uri": redirect_uri,
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    return Flow(state, nonce, verifier, f"{meta['authorization_endpoint']}?{params}")


def finish(cfg: ServerConfig, code: str, redirect_uri: str, verifier: str, nonce: str) -> dict:
    """Exchange the code and return the verified id_token claims."""
    meta = discovery(cfg.oidc_issuer)
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": cfg.oidc_client_id, "code_verifier": verifier}
    if cfg.oidc_client_secret:
        data["client_secret"] = secret_box.decrypt(cfg.oidc_client_secret, secret_box.OIDC)
    try:
        r = httpx.post(meta["token_endpoint"], data=data, timeout=10)
        r.raise_for_status()
        id_token = r.json()["id_token"]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise OidcError(f"El proveedor no entregó el token: {e}") from e
    return verify_id_token(id_token, cfg, meta, nonce)


def verify_id_token(id_token: str, cfg: ServerConfig, meta: dict, nonce: str) -> dict:
    jwks = _get(meta["jwks_uri"])
    try:
        claims = jwt.decode(
            id_token, jwks, algorithms=["RS256", "ES256", "PS256"], audience=cfg.oidc_client_id,
            issuer=meta.get("issuer", cfg.oidc_issuer), options={"verify_at_hash": False},
        )
    except Exception as e:  # noqa: BLE001 — any validation failure is a refusal
        raise OidcError(f"Token inválido: {e}") from e
    if claims.get("nonce") != nonce:
        raise OidcError("El nonce no coincide")
    return claims


def subject(cfg: ServerConfig, claims: dict) -> str:
    return f"{cfg.oidc_issuer.rstrip('/')}|{claims['sub']}"
