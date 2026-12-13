"""Client API sessions: refresh without a new login, and disconnect frees the single session."""
from datetime import datetime, timezone

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services.auth_service import hash_password

import pytest


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


def _setup(db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    user = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(user)
    db.commit()
    return user


def test_refresh_returns_new_tokens_and_rotates_the_old_one(client, db):
    _setup(db)
    login = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"})
    assert login.status_code == 200, login.text
    old = login.json()["refresh_token"]

    r = client.post("/api/v1/client/refresh", json={"refresh_token": old})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"] and r.json()["refresh_token"] != old
    # The used refresh token cannot be replayed.
    assert client.post("/api/v1/client/refresh", json={"refresh_token": old}).status_code == 401


def test_refresh_works_while_the_device_is_connected(client, db):
    """Re-login is refused (409) while connected; refresh is how an agent renews its session."""
    _setup(db)
    login = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"}).json()
    peer = db.query(Peer).one()
    peer.last_seen_at = datetime.now(timezone.utc)
    db.commit()
    assert client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"}).status_code == 409
    assert client.post("/api/v1/client/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 200


def test_disconnect_lets_the_next_login_in_right_away(client, db):
    _setup(db)
    login = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"}).json()
    peer = db.query(Peer).one()
    peer.last_seen_at = datetime.now(timezone.utc)
    db.commit()
    r = client.post("/api/v1/client/disconnect", headers={"Authorization": f"Bearer {login['access_token']}"})
    assert r.status_code == 200
    assert client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"}).status_code == 200
