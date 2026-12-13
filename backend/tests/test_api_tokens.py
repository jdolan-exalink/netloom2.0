"""Personal API tokens: bearer auth on the dashboard API for scripts and netloomctl."""
from datetime import datetime, timedelta

import pytest

from app.models.api_token import ApiToken
from app.models.audit import AuditLog
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import api_token_service
from app.services.auth_service import create_access_token, hash_password


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})  # CI has no `wg` binary
    monkeypatch.setattr(wg_service, "is_interface_up", lambda: False)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture
def admin(db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    return user


def _login_cookies(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"


def _logout(client):
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)


def _create(client, user, **kw):
    _login_cookies(client, user)
    r = client.post("/api/tokens", json={"name": "ci", **kw})
    assert r.status_code == 201, r.text
    _logout(client)
    return r.json()


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_token_shown_once_and_only_its_hash_is_stored(client, db, admin):
    created = _create(client, admin)
    raw = created["token"]
    assert raw.startswith("nlt_") and len(raw) > 40 and created["status"] == "active"
    row = db.query(ApiToken).one()
    assert row.token_hash == api_token_service.hash_token(raw)
    assert raw not in (row.token_hash, row.prefix) and raw.startswith(row.prefix)
    listed = client.get("/api/tokens", headers=_bearer(raw)).json()
    assert len(listed) == 1 and "token" not in listed[0] and "token_hash" not in listed[0]
    assert listed[0]["prefix"] == created["prefix"]
    assert db.query(AuditLog).filter(AuditLog.action == "api_token.create").count() == 1


def test_expiry_is_set_from_days(client, db, admin):
    created = _create(client, admin, expires_in_days=30)
    exp = datetime.fromisoformat(created["expires_at"])
    assert timedelta(days=29) < exp - datetime.utcnow() <= timedelta(days=30)


def test_bearer_works_on_admin_endpoint_and_updates_last_used(client, db, admin):
    raw = _create(client, admin)["token"]
    r = client.get("/api/peers", headers=_bearer(raw))
    assert r.status_code == 200, r.text
    assert db.query(ApiToken).one().last_used_at is not None
    assert client.get("/api/auth/me", headers=_bearer(raw)).json()["username"] == "root"


def test_bearer_needs_no_csrf_for_mutations(client, db, admin):
    raw = _create(client, admin)["token"]
    r = client.post("/api/groups", json={"name": "soporte"}, headers=_bearer(raw))
    assert r.status_code == 201, r.text


def test_cookie_auth_still_requires_csrf(client, db, admin):
    client.cookies.set("netloom_token", create_access_token(admin.id))
    r = client.post("/api/groups", json={"name": "soporte"})
    assert r.status_code == 403 and "CSRF" in r.json()["detail"]


def test_bearer_with_session_cookie_still_requires_csrf(client, db, admin):
    """A bearer header must not switch off CSRF for a request the browser also sends cookies with."""
    raw = _create(client, admin)["token"]
    client.cookies.set("netloom_token", create_access_token(admin.id))
    r = client.post("/api/groups", json={"name": "soporte"}, headers=_bearer(raw))
    assert r.status_code == 403 and "CSRF" in r.json()["detail"]


def test_non_token_bearer_is_not_csrf_exempt(client, db, admin):
    r = client.post("/api/groups", json={"name": "x"}, headers=_bearer(create_access_token(admin.id)))
    assert r.status_code == 403  # a JWT in the header is not a personal API token


@pytest.mark.parametrize("token", ["nlt_garbage", "nlt_", "nlt_" + "A" * 43])
def test_garbage_token_rejected(client, db, admin, token):
    r = client.get("/api/peers", headers=_bearer(token))
    assert r.status_code == 401


def test_revoked_token_rejected(client, db, admin):
    created = _create(client, admin)
    raw = created["token"]
    r = client.delete(f"/api/tokens/{created['id']}", headers=_bearer(raw))
    assert r.status_code == 204, r.text
    assert client.get("/api/peers", headers=_bearer(raw)).status_code == 401
    assert db.query(AuditLog).filter(AuditLog.action == "api_token.revoke").count() == 1
    _login_cookies(client, admin)
    assert client.get("/api/tokens").json()[0]["status"] == "revoked"


def test_expired_token_rejected(client, db, admin):
    raw = _create(client, admin, expires_in_days=1)["token"]
    row = db.query(ApiToken).one()
    row.expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.get("/api/peers", headers=_bearer(raw)).status_code == 401


def test_inactive_owner_rejected(client, db, admin):
    raw = _create(client, admin)["token"]
    admin.is_active = False
    db.commit()
    assert client.get("/api/peers", headers=_bearer(raw)).status_code == 403


def test_non_admin_token_cannot_reach_admin_endpoints(client, db, admin):
    user = User(username="ana", password_hash=hash_password("secret123"), is_admin=False, must_change_password=False)
    db.add(user)
    db.commit()
    _, raw = api_token_service.create_token(db, user.id, "x", None)
    assert client.get("/api/peers", headers=_bearer(raw)).status_code == 403
    assert client.post("/api/tokens", json={"name": "y"}, headers=_bearer(raw)).status_code == 403
    assert client.get("/api/auth/me", headers=_bearer(raw)).json()["username"] == "ana"


def test_non_admin_cannot_manage_tokens(client, db, admin):
    user = User(username="ana", password_hash=hash_password("secret123"), is_admin=False, must_change_password=False)
    db.add(user)
    db.commit()
    _, ana_raw = api_token_service.create_token(db, user.id, "ana", None)
    admin_tok = _create(client, admin)
    assert client.get("/api/tokens", headers=_bearer(ana_raw)).status_code == 403
    assert client.delete(f"/api/tokens/{admin_tok['id']}", headers=_bearer(ana_raw)).status_code == 403


def test_list_shows_only_own_tokens_and_admin_can_revoke_others(client, db, admin):
    other = User(username="beto", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(other)
    db.commit()
    _, other_raw = api_token_service.create_token(db, other.id, "beto", None)
    admin_tok = _create(client, admin)
    assert [t["name"] for t in client.get("/api/tokens", headers=_bearer(other_raw)).json()] == ["beto"]
    other_id = db.query(ApiToken).filter(ApiToken.user_id == other.id).one().id
    assert client.delete(f"/api/tokens/{other_id}", headers=_bearer(admin_tok["token"])).status_code == 204
    assert client.get("/api/auth/me", headers=_bearer(other_raw)).status_code == 401


def test_unknown_token_id_is_404(client, db, admin):
    raw = _create(client, admin)["token"]
    assert client.delete("/api/tokens/999", headers=_bearer(raw)).status_code == 404


def test_create_validates_input(client, db, admin):
    _login_cookies(client, admin)
    assert client.post("/api/tokens", json={"name": "  "}).status_code == 422
    assert client.post("/api/tokens", json={"name": "x", "expires_in_days": 0}).status_code == 422


def test_repeated_bad_tokens_get_rate_limited(client, db, admin):
    from app.middleware import rate_limit
    raw = _create(client, admin)["token"]
    for _ in range(rate_limit.MAX_ATTEMPTS):
        assert client.get("/api/peers", headers=_bearer("nlt_wrong")).status_code == 401
    assert client.get("/api/peers", headers=_bearer("nlt_wrong")).status_code == 429
    # While blocked, even a valid token from that IP waits.
    assert client.get("/api/peers", headers=_bearer(raw)).status_code == 429


def test_valid_tokens_are_never_rate_limited(client, db, admin):
    from app.middleware import rate_limit
    raw = _create(client, admin)["token"]
    for _ in range(rate_limit.MAX_ATTEMPTS + 5):
        assert client.get("/api/groups", headers=_bearer(raw)).status_code == 200


def test_cli_download_requires_admin(client, db, admin):
    assert client.get("/api/tokens/cli").status_code == 401
    raw = _create(client, admin)["token"]
    r = client.get("/api/tokens/cli", headers=_bearer(raw))
    assert r.status_code == 200 and b"netloomctl" in r.content
