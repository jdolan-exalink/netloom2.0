"""Dashboard roles, TOTP second factor and OpenID Connect sign-in."""
import time
import urllib.parse

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt

from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import oidc_service, rbac, totp
from app.services.auth_service import create_access_token, hash_password


# ── TOTP ───────────────────────────────────────────────────────────────────────

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"


@pytest.mark.parametrize("t,code", [(59, "287082"), (1111111109, "081804"), (1234567890, "005924")])
def test_totp_matches_rfc6238_vectors(t, code):
    assert totp.code_at(RFC_SECRET, t // 30) == code
    assert totp.verify(RFC_SECRET, code, now=t)


def test_totp_accepts_one_step_of_drift_only():
    code = totp.code_at(RFC_SECRET, 1000)
    assert totp.verify(RFC_SECRET, code, now=1001 * 30)
    assert not totp.verify(RFC_SECRET, code, now=1003 * 30)
    assert not totp.verify(RFC_SECRET, "12345", now=0)


def test_recovery_codes_work_once():
    codes, stored = totp.new_recovery_codes()
    left = totp.use_recovery_code(stored, codes[0].upper())
    assert left is not None
    assert totp.use_recovery_code(left, codes[0]) is None


def test_provisioning_uri():
    assert totp.provisioning_uri("ABC", "ana@x").startswith("otpauth://totp/NetLoom%3Aana%40x?secret=ABC")


# ── Roles ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("role,method,path,ok", [
    ("admin", "PUT", "/api/dns", True),
    ("viewer", "GET", "/api/users", True),
    ("viewer", "POST", "/api/peers", False),
    ("viewer", "POST", "/api/auth/mfa/setup", True),
    ("viewer", "POST", "/api/tokens", True),
    ("operator", "POST", "/api/peers/3/toggle", True),
    ("operator", "POST", "/api/enrollment-keys", True),
    ("operator", "PUT", "/api/dns", False),
    ("operator", "PATCH", "/api/users/2", False),
    ("operator", "POST", "/api/peersX", False),
    ("weird", "DELETE", "/api/peers/1", False),
])
def test_role_policy(role, method, path, ok):
    assert rbac.allowed(role, method, path) is ok


def _user(db, name, role="admin", password="secret123", **kw):
    u = User(username=name, password_hash=hash_password(password), is_admin=True, must_change_password=False,
             role=role, **kw)
    db.add(u)
    db.commit()
    return u


def _as(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"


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


def test_viewer_reads_but_cannot_change(client, db, server):
    _user(db, "root")
    viewer = _user(db, "mira", role="viewer")
    _as(client, viewer)
    assert client.get("/api/v1/users").status_code == 200
    r = client.patch(f"/api/v1/users/{viewer.id}", json={"email": "x@y.z"})
    assert r.status_code == 403 and "rol" in r.json()["detail"]
    assert client.post("/api/enrollment-keys", json={"name": "k"}).status_code == 403


def test_operator_manages_devices_but_not_settings(client, db, server):
    _user(db, "root")
    _as(client, _user(db, "ops", role="operator"))
    assert client.post("/api/enrollment-keys", json={"name": "k"}).status_code == 201
    assert client.put("/api/dns", json={"enabled": True}).status_code == 403


def test_the_last_full_admin_cannot_be_demoted(client, db, server):
    root = _user(db, "root")
    _as(client, root)
    r = client.patch(f"/api/v1/users/{root.id}", json={"role": "viewer"})
    assert r.status_code == 400
    other = _user(db, "otra")
    assert client.patch(f"/api/v1/users/{other.id}", json={"role": "operator"}).json()["role"] == "operator"


# ── MFA ────────────────────────────────────────────────────────────────────────

def _login(client, otp=None, password="secret123"):
    client.cookies.clear()
    body = {"username": "root", "password": password}
    if otp is not None:
        body["otp"] = otp
    return client.post("/api/auth/login", json=body)


def _enable_mfa(client, db, user):
    _as(client, user)
    setup = client.post("/api/auth/mfa/setup").json()
    assert setup["uri"].startswith("otpauth://") and "<svg" in setup["qr_svg"]
    assert client.post("/api/auth/mfa/enable", json={"code": "000000"}).status_code == 400
    r = client.post("/api/auth/mfa/enable", json={"code": totp.code_at(setup["secret"], int(time.time() // 30))})
    assert r.status_code == 200, r.text
    return setup["secret"], r.json()["recovery_codes"]


def test_mfa_login_flow_with_totp_and_recovery_codes(client, db, server):
    root = _user(db, "root")
    secret, codes = _enable_mfa(client, db, root)
    assert len(codes) == 8
    assert _login(client).json()["detail"] == "mfa_required"
    assert _login(client, otp="123456").json()["detail"] == "mfa_invalid"
    ok = _login(client, otp=totp.code_at(secret, int(time.time() // 30)))
    assert ok.status_code == 200 and "netloom_token" in ok.cookies
    assert _login(client, otp=codes[0]).status_code == 200
    assert _login(client, otp=codes[0]).status_code == 401  # used up
    db.refresh(root)
    assert root.totp_secret and secret not in root.totp_secret  # stored encrypted


def test_mfa_disable_needs_password_and_code_and_admin_can_reset(client, db, server):
    root = _user(db, "root")
    other = _user(db, "otra")
    secret, _codes = _enable_mfa(client, db, other)
    code = totp.code_at(secret, int(time.time() // 30))
    assert client.post("/api/auth/mfa/disable", json={"password": "mala", "code": code}).status_code == 400
    _as(client, root)
    assert client.post(f"/api/auth/mfa/reset/{other.id}").status_code == 200
    db.refresh(other)
    assert not other.totp_enabled and other.totp_secret is None


def test_required_mfa_blocks_admins_without_it_until_they_set_it_up(client, db, server):
    root = _user(db, "root")
    other = _user(db, "otra")
    _as(client, root)
    assert client.put("/api/system/sso", json={"mfa_required": True}).status_code == 409  # would lock root out
    _enable_mfa(client, db, root)
    assert client.put("/api/system/sso", json={"mfa_required": True}).status_code == 200
    _as(client, other)
    assert client.get("/api/peers").json()["detail"] == "mfa_setup_required"
    assert client.get("/api/auth/me").json()["mfa_setup_required"] is True
    assert client.post("/api/auth/mfa/setup").status_code == 200  # still reachable


# ── OIDC ───────────────────────────────────────────────────────────────────────

ISSUER = "https://idp.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
JWK = {**jwk.construct(KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo), "RS256").to_dict(), "kid": "k1"}
META = {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/jwks"}


class _Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def idp(monkeypatch, db, server):
    oidc_service._cache.clear()
    claims = {"sub": "abc", "email": "ana@corp.com", "email_verified": True}

    def fake_get(url, timeout=10):
        return _Resp(META if url.endswith("openid-configuration") else {"keys": [JWK]})

    def fake_post(url, data, timeout=10):
        assert data["code_verifier"] and data["client_secret"] == "s3cret"
        token = jwt.encode({**claims, "iss": ISSUER, "aud": "netloom", "exp": int(time.time()) + 300,
                            "iat": int(time.time()), "nonce": state["nonce"]}, PEM, algorithm="RS256",
                           headers={"kid": "k1"})
        return _Resp({"id_token": token})

    state = {"nonce": None}
    monkeypatch.setattr(oidc_service.httpx, "get", fake_get)
    monkeypatch.setattr(oidc_service.httpx, "post", fake_post)
    return state, claims


def _configure(client, db):
    root = _user(db, "root", email="root@corp.com")
    _as(client, root)
    r = client.put("/api/system/sso", json={"oidc_enabled": True, "oidc_issuer": ISSUER + "/", "oidc_client_id": "netloom",
                                            "oidc_client_secret": "s3cret", "oidc_button_label": "Google"})
    assert r.status_code == 200, r.text
    assert r.json()["has_client_secret"] and r.json()["redirect_uri"].endswith("/api/auth/oidc/callback")
    client.cookies.clear()
    return root


def _round_trip(client, state):
    start = client.get("/api/auth/oidc/start", follow_redirects=False)
    assert start.status_code == 303
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start.headers["location"]).query))
    assert q["code_challenge_method"] == "S256" and q["client_id"] == "netloom"
    state["nonce"] = q["nonce"]
    return client.get(f"/api/auth/oidc/callback?code=c&state={q['state']}", follow_redirects=False)


def test_sso_signs_in_an_admin_matched_by_verified_email(client, db, idp):
    state, _claims = idp
    _configure(client, db)
    ana = _user(db, "ana", email="Ana@corp.com")
    assert client.get("/api/auth/oidc/info").json() == {"enabled": True, "label": "Google"}
    r = _round_trip(client, state)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "netloom_token" in r.cookies
    db.refresh(ana)
    assert ana.oidc_subject == f"{ISSUER}|abc"


def test_sso_refuses_unknown_people_and_bad_state(client, db, idp):
    state, claims = idp
    _configure(client, db)
    claims["email"] = "nadie@corp.com"
    r = _round_trip(client, state)
    assert "sso_error" in r.headers["location"] and "netloom_token" not in r.cookies
    bad = client.get("/api/auth/oidc/callback?code=c&state=otro", follow_redirects=False)
    assert "sso_error" in bad.headers["location"]


def test_sso_rejects_a_token_for_another_client(client, db, idp, monkeypatch):
    state, _ = idp
    _configure(client, db)
    _user(db, "ana", email="ana@corp.com")
    monkeypatch.setattr(oidc_service.httpx, "post", lambda url, data, timeout=10: _Resp({"id_token": jwt.encode(
        {"sub": "abc", "email": "ana@corp.com", "iss": ISSUER, "aud": "otra-app", "exp": int(time.time()) + 300,
         "nonce": state["nonce"]}, PEM, algorithm="RS256", headers={"kid": "k1"})}))
    r = _round_trip(client, state)
    assert "sso_error" in r.headers["location"]


def test_sso_settings_need_https_and_a_full_admin(client, db, server):
    _user(db, "root")
    _as(client, _user(db, "ops", role="operator"))
    assert client.put("/api/system/sso", json={"oidc_enabled": False}).status_code == 403
    _as(client, db.query(User).filter_by(username="root").first())
    assert client.put("/api/system/sso", json={"oidc_issuer": "http://idp"}).status_code == 422
    assert client.put("/api/system/sso", json={"oidc_enabled": True}).status_code == 422
