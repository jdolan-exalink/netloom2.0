"""Tokens are scoped to one API, cookies are Secure over HTTPS, weak secrets stop the server."""
import pytest
from fastapi.testclient import TestClient

from app.models.user import User
from app.services.auth_service import (
    CLIENT,
    DASHBOARD,
    create_access_token,
    create_refresh_token,
    hash_password,
    insecure_secret_reason,
    verify_refresh_token,
    verify_token,
)


def test_access_tokens_only_work_on_their_own_api():
    client_token = create_access_token(7, CLIENT)
    dashboard_token = create_access_token(7, DASHBOARD)
    assert verify_token(client_token, CLIENT) == 7
    assert verify_token(client_token, DASHBOARD) is None
    assert verify_token(dashboard_token, CLIENT) is None


def test_device_token_does_not_open_the_dashboard(client, db):
    admin = User(username="root", password_hash="x", is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(admin.id, CLIENT))
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.set("netloom_token", create_access_token(admin.id, DASHBOARD))
    assert client.get("/api/auth/me").status_code == 200


def test_refresh_tokens_only_renew_their_own_api(db):
    user = User(username="root", password_hash="x", is_admin=True)
    db.add(user)
    db.commit()
    device = create_refresh_token(db, user.id, audience=CLIENT)
    assert verify_refresh_token(db, device, DASHBOARD) is None
    assert verify_refresh_token(db, device, CLIENT) is not None


@pytest.mark.parametrize("secret", ["change-me-to-a-random-string", "", "short"])
def test_weak_secrets_are_refused(secret):
    assert insecure_secret_reason(secret)


def test_a_random_secret_is_accepted():
    assert insecure_secret_reason("3f" * 32) is None


def test_server_refuses_to_start_with_the_example_secret(monkeypatch):
    from app.config import settings
    from app.main import app, lifespan

    monkeypatch.setattr(settings, "secret_key", "change-me-to-a-random-string")

    async def run():
        async with lifespan(app):
            pass

    import asyncio
    with pytest.raises(RuntimeError, match="openssl rand"):
        asyncio.run(run())


def test_session_cookies_are_secure_over_https(client, db):
    db.add(User(username="root", password_hash=hash_password("adminpass1"), is_admin=True,
                must_change_password=False))
    db.commit()
    r = client.post("https://testserver/api/auth/login", json={"username": "root", "password": "adminpass1"})
    assert r.status_code == 200, r.text
    cookies = r.headers.get_list("set-cookie")
    assert len(cookies) == 3 and all("secure" in c.lower() for c in cookies)

    plain = client.post("http://testserver/api/auth/login", json={"username": "root", "password": "adminpass1"})
    assert not any("secure" in c.lower() for c in plain.headers.get_list("set-cookie"))


def test_client_api_app_limits_login_attempts():
    from app.client_app import app as client_app
    from app.database import get_db
    from app.middleware import rate_limit

    client_app.dependency_overrides[get_db] = lambda: None
    try:
        api = TestClient(client_app)
        codes = [api.post("/api/v1/client/login", json={}).status_code for _ in range(rate_limit.MAX_ATTEMPTS + 1)]
    finally:
        client_app.dependency_overrides.pop(get_db, None)
    assert codes[-1] == 429
