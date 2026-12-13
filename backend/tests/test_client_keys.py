"""Client-managed keys: the device sends only its public key; rotation from the device."""
import base64
import os

import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password


def _pub() -> str:
    return base64.b64encode(os.urandom(32)).decode()


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})  # CI has no `wg` binary
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


@pytest.fixture
def setup(db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    db.add(User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False))
    db.commit()


def _login(client, **extra):
    r = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_login_with_public_key_keeps_the_private_key_off_the_server(client, db, setup):
    pub = _pub()
    s = _login(client, public_key=pub)
    peer = db.query(Peer).one()
    assert (peer.public_key, peer.private_key, peer.key_source) == (pub, "", "client")
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {s['access_token']}"}).json()
    assert cfg["peer"]["private_key"] is None


def test_without_public_key_nothing_changes(client, db, setup):
    s = _login(client)
    peer = db.query(Peer).one()
    assert peer.key_source == "server" and peer.private_key
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {s['access_token']}"}).json()
    assert cfg["peer"]["private_key"] == peer.private_key


@pytest.mark.parametrize("bad", ["nope", "A" * 44, base64.b64encode(os.urandom(31)).decode()])
def test_invalid_public_keys_are_refused(client, db, setup, bad):
    r = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123", "public_key": bad})
    assert r.status_code == 400


def test_rotate_key_swaps_the_public_key(client, db, setup):
    s = _login(client, public_key=_pub())
    new = _pub()
    r = client.post("/api/v1/client/rotate-key", json={"public_key": new},
                    headers={"Authorization": f"Bearer {s['access_token']}"})
    assert r.status_code == 200, r.text
    peer = db.query(Peer).one()
    db.refresh(peer)
    assert peer.public_key == new and peer.key_rotated_at is not None


def test_a_key_used_by_another_device_is_refused(client, db, setup):
    other = Peer(name="x", peer_type="roadwarrior", private_key="", public_key=_pub(), assigned_ip="100.169.0.99/32")
    db.add(other)
    db.commit()
    r = client.post("/api/v1/client/login",
                    json={"username": "ana", "password": "secreta123", "public_key": other.public_key})
    assert r.status_code == 400 and "otro equipo" in r.json()["detail"]


def test_enroll_with_public_key(client, db, setup):
    admin = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(admin.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    key = client.post("/api/enrollment-keys", json={"name": "srv"}).json()["key"]
    pub = _pub()
    r = client.post("/api/v1/client/enroll", json={"key": key, "hostname": "db-01", "public_key": pub})
    assert r.status_code == 201, r.text
    peer = db.get(Peer, r.json()["device_id"])
    assert peer.public_key == pub and peer.key_source == "client" and peer.private_key == ""


def test_admin_cannot_download_or_regenerate_a_client_key(client, db, setup):
    _login(client, public_key=_pub())
    peer = db.query(Peer).one()
    admin = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(admin.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    for path in ("config", "qrcode", "config/mikrotik", "config/opnsense"):
        r = client.get(f"/api/peers/{peer.id}/{path}")
        assert r.status_code == 409, (path, r.status_code, r.text)
    assert client.post(f"/api/peers/{peer.id}/regenerate-keys").status_code == 409
    listed = client.get(f"/api/peers/{peer.id}").json()
    assert listed["key_source"] == "client"
