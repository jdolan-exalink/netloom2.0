"""SSO for the desktop app: the hub brokers the OIDC login, the app collects the session."""
import base64
import os
import time
import urllib.parse

import pytest
from jose import jwt

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import oidc_service
from app.services.auth_service import hash_password
from tests.test_roles_mfa_oidc import ISSUER, JWK, META, PEM, _Resp, _as, _user


def _pub() -> str:
    return base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def server(db, monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(cfg)
    db.commit()
    return cfg


@pytest.fixture
def idp(monkeypatch, db, server):
    oidc_service._cache.clear()
    claims = {"sub": "abc", "email": "ana@corp.com", "email_verified": True}
    seen = {"nonce": None}

    def fake_get(url, timeout=10):
        return _Resp(META if url.endswith("openid-configuration") else {"keys": [JWK]})

    def fake_post(url, data, timeout=10):
        assert data["code_verifier"] and data["redirect_uri"].endswith("/api/auth/oidc/callback")
        token = jwt.encode({**claims, "iss": ISSUER, "aud": "netloom", "exp": int(time.time()) + 300,
                            "iat": int(time.time()), "nonce": seen["nonce"]}, PEM, algorithm="RS256",
                           headers={"kid": "k1"})
        return _Resp({"id_token": token})

    monkeypatch.setattr(oidc_service.httpx, "get", fake_get)
    monkeypatch.setattr(oidc_service.httpx, "post", fake_post)
    return seen, claims


def _configure(client, db, **extra):
    root = _user(db, "root", email="root@corp.com")
    _as(client, root)
    r = client.put("/api/system/sso", json={"oidc_enabled": True, "oidc_issuer": ISSUER, "oidc_client_id": "netloom",
                                            "oidc_client_secret": "s3cret", "oidc_button_label": "Google", **extra})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)
    return root


# --- Task 1 ----------------------------------------------------------------------------------

def test_put_sso_saves_the_redirect_uri(client, db, idp):
    _configure(client, db)
    cfg = db.query(ServerConfig).one()
    db.refresh(cfg)
    assert cfg.oidc_redirect_uri and cfg.oidc_redirect_uri.endswith("/api/auth/oidc/callback")


def test_client_settings_advertise_sso(client, db, idp):
    assert client.get("/api/v1/client/settings").json()["sso"] == {"enabled": False, "label": None}
    _configure(client, db)
    assert client.get("/api/v1/client/settings").json()["sso"] == {"enabled": True, "label": "Google"}
    cfg = db.query(ServerConfig).one()
    cfg.oidc_redirect_uri = None  # configured before this version: not offered until saved again
    db.commit()
    assert client.get("/api/v1/client/settings").json()["sso"]["enabled"] is False


def test_autoprovision_setting_round_trip(client, db, idp):
    root = _configure(client, db)
    _as(client, root)
    assert client.get("/api/system/sso").json()["oidc_client_autoprovision"] is True
    r = client.put("/api/system/sso", json={"oidc_client_autoprovision": False})
    assert r.status_code == 200 and r.json()["oidc_client_autoprovision"] is False
