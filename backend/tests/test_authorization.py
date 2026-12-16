"""The admin dashboard API is for administrators only.

Device owners (non-admin users) sign in through the client API. Every dashboard
endpoint must refuse them, so a new endpoint without `require_admin` fails here.
"""
import re

import pytest

from app.main import app
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password

# Endpoints any visitor or any signed-in user may call.
OPEN = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/refresh"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/change-password"),
    ("GET", "/api/auth/me"),
    # Single sign-on round trip and the login page's SSO button.
    ("GET", "/api/auth/oidc/info"),
    ("GET", "/api/auth/oidc/start"),
    ("GET", "/api/auth/oidc/callback"),
    # The app's SSO sign-in opens this in the system browser (no dashboard session there).
    ("GET", "/api/auth/oidc/client/{login_id}"),
    # Its code form: guarded by the signed-in browser's SameSite=Strict cookie and the code.
    ("POST", "/api/auth/oidc/client/{login_id}/confirm"),
    # The invite page (docs/INVITACIONES.md): the token in the link is the credential.
    ("GET", "/api/auth/invitations/{token}"),
    ("POST", "/api/auth/invitations/{token}/accept"),
    # App installers (docs/DESCARGAS.md): public like the GitHub releases they come from.
    ("GET", "/api/downloads"),
    ("GET", "/api/downloads/{platform}"),
    ("GET", "/api/version"),
    ("GET", "/api/system/health"),
    # Own password only; checked inside the handler (see test below).
    ("POST", "/api/v1/users/{user_id}/change-password"),
}
CLIENT_API = "/api/v1/client"
SCIM_API = "/api/scim/"  # identity providers, by nls_ token only (tests/test_scim.py)
MDM_PUSH = "/api/v1/device-compliance"  # MDM/EDR tools, by nlc_ token only (tests/test_mdm.py)


def _dashboard_routes():
    # The OpenAPI schema lists every route, including lazily included routers.
    for path, ops in sorted(app.openapi()["paths"].items()):
        if not path.startswith("/api/") or path.startswith((CLIENT_API, SCIM_API, MDM_PUSH)):
            continue
        for method in sorted(ops):
            method = method.upper()
            if method in {"HEAD", "OPTIONS"} or (method, path) in OPEN:
                continue
            yield method, path


@pytest.fixture
def member(client, db):
    user = User(username="juan", password_hash=hash_password("secret123"), is_admin=False,
                must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def test_there_are_dashboard_routes_to_check():
    assert len(list(_dashboard_routes())) > 80


@pytest.mark.parametrize("method,path", list(_dashboard_routes()))
def test_non_admin_is_refused_everywhere(client, member, method, path):
    url = re.sub(r"\{[^}]+\}", "1", path)
    r = client.request(method, url, json={})
    assert r.status_code == 403, f"{method} {path} -> {r.status_code} {r.text[:200]}"


def test_non_admin_cannot_sign_in_to_the_dashboard(client, db):
    db.add(User(username="juan", password_hash=hash_password("secret123"), is_admin=False,
                must_change_password=False))
    db.commit()
    r = client.post("/api/auth/login", json={"username": "juan", "password": "secret123"})
    assert r.status_code == 403
    assert "netloom_token" not in r.cookies


def test_non_admin_cannot_change_someone_elses_password(client, member, db):
    other = User(username="ana", password_hash=hash_password("secret123"), is_admin=True)
    db.add(other)
    db.commit()
    r = client.post(f"/api/v1/users/{other.id}/change-password",
                    json={"current_password": "x", "new_password": "otraclave123",
                          "new_password_confirm": "otraclave123"})
    assert r.status_code == 403


def test_a_dashboard_session_cannot_use_the_scim_api(client, db):
    from tests.test_overlays import _as, _user
    _as(client, _user(db, "root"))
    assert client.get("/api/scim/v2/Users").status_code == 401


def test_a_dashboard_session_cannot_push_device_compliance(client, db):
    from tests.test_overlays import _as, _user
    _as(client, _user(db, "root"))
    assert client.post("/api/v1/device-compliance", json={"devices": []}).status_code == 401
