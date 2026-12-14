"""Device approval: with the setting on, new devices and new keys wait for an admin."""
import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services.auth_service import create_access_token, hash_password


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def cfg(db):
    c = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(c)
    db.commit()
    return c


@pytest.fixture
def admin(client, db, cfg):
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


# --- Task 1: model, migration, setting ---------------------------------------------------

def test_defaults_after_migration_are_approved(db, cfg):
    peer = Peer(name="p", peer_type="roadwarrior", private_key="x", public_key="y", assigned_ip="100.169.0.9/32")
    db.add(peer)
    db.commit()
    db.refresh(peer)
    assert peer.approval_status == "approved"
    assert peer.pending_public_key is None
    db.refresh(cfg)
    assert cfg.device_approval_required is False


def test_setting_round_trip(client, admin):
    r = client.put("/api/system/server-config", json={"device_approval_required": True})
    assert r.status_code == 200, r.text
    assert r.json()["device_approval_required"] is True
    assert client.get("/api/system/server-config").json()["device_approval_required"] is True


def test_enrollment_key_preapproved_default(client, admin):
    r = client.post("/api/enrollment-keys", json={"name": "srv"})
    assert r.status_code == 201, r.text
    assert r.json()["preapproved"] is True
    r = client.post("/api/enrollment-keys", json={"name": "srv2", "preapproved": False})
    assert r.json()["preapproved"] is False


# --- Task 2: login and enroll ask for approval ------------------------------------------

import base64  # noqa: E402
import os  # noqa: E402


def _pub() -> str:
    return base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def ana(db, cfg):
    user = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def required(db, cfg):
    cfg.device_approval_required = True
    db.commit()


def _login(client, **extra):
    r = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123", **extra})
    return r


def _bearer(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def _approved_device(client, db, key):
    """Ana's device, created and approved with ``key`` while the setting was off."""
    cfg = db.query(ServerConfig).one()
    cfg.device_approval_required = False
    db.commit()
    assert _login(client, public_key=key).status_code == 200
    cfg.device_approval_required = True
    db.commit()
    return db.query(Peer).filter(Peer.user_id.isnot(None)).one()


def test_first_login_creates_pending_device(client, db, ana, required):
    r = _login(client, public_key=_pub())
    assert r.status_code == 200, r.text
    assert r.json()["approval_status"] == "pending"
    peer = db.query(Peer).filter(Peer.user_id == ana.id).one()
    assert (peer.approval_status, peer.is_enabled) == ("pending", False)
    cfg = client.get("/api/v1/client/config", headers=_bearer(r.json()))
    assert cfg.status_code == 200, cfg.text
    assert cfg.json()["approval_status"] == "pending"
    assert cfg.json()["interface"]["allowed_ips"] == []
    version = client.get("/api/v1/client/config/version", headers=_bearer(r.json())).json()
    assert version["approval_status"] == "pending"


def test_login_with_new_key_keeps_old_key(client, db, ana, required):
    a, b = _pub(), _pub()
    peer = _approved_device(client, db, a)
    r = _login(client, public_key=b)
    assert r.status_code == 200, r.text
    assert r.json()["approval_status"] == "pending"
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key, peer.approval_status, peer.is_enabled) == (a, b, "approved", True)
    cfg = client.get("/api/v1/client/config", headers=_bearer(r.json())).json()
    assert cfg["approval_status"] == "pending" and cfg["interface"]["allowed_ips"]


def test_repeated_login_while_pending(client, db, ana, required):
    b = _pub()
    assert _login(client, public_key=b).json()["approval_status"] == "pending"
    assert _login(client, public_key=b).json()["approval_status"] == "pending"
    assert db.query(Peer).filter(Peer.user_id == ana.id).count() == 1
    a = _pub()
    db.query(Peer).delete()
    db.commit()
    peer = _approved_device(client, db, a)
    _login(client, public_key=b)
    _login(client, public_key=b)
    db.refresh(peer)
    assert db.query(Peer).filter(Peer.user_id == ana.id).count() == 1
    assert (peer.public_key, peer.pending_public_key) == (a, b)


def test_pending_key_clash_is_400(client, db, ana, required):
    peer = _approved_device(client, db, _pub())
    other = Peer(name="x", peer_type="roadwarrior", private_key="", public_key=_pub(), assigned_ip="100.169.0.99/32")
    db.add(other)
    db.commit()
    r = _login(client, public_key=other.public_key)
    assert r.status_code == 400 and "otro equipo" in r.json()["detail"]
    db.refresh(peer)
    assert peer.pending_public_key is None


def test_same_key_login_is_approved(client, db, ana, required):
    a = _pub()
    _approved_device(client, db, a)
    r = _login(client, public_key=a)
    assert r.json()["approval_status"] == "approved"


def test_rotate_key_never_pending(client, db, ana, required):
    a, new = _pub(), _pub()
    peer = _approved_device(client, db, a)
    body = _login(client, public_key=a).json()
    r = client.post("/api/v1/client/rotate-key", json={"public_key": new}, headers=_bearer(body))
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key) == (new, None)


def test_switch_off_keeps_old_behaviour(client, db, ana):
    a, b = _pub(), _pub()
    assert _login(client, public_key=a).json()["approval_status"] == "approved"
    assert _login(client, public_key=b).json()["approval_status"] == "approved"
    peer = db.query(Peer).filter(Peer.user_id == ana.id).one()
    assert (peer.public_key, peer.pending_public_key, peer.is_enabled) == (b, None, True)


def _enroll_key(client, **kw):
    r = client.post("/api/enrollment-keys", json={"name": "srv", **kw})
    assert r.status_code == 201, r.text
    return r.json()["key"]


def test_enroll_not_preapproved_is_pending(client, db, admin, required):
    key = _enroll_key(client, preapproved=False)
    r = client.post("/api/v1/client/enroll", json={"key": key, "hostname": "db-01", "public_key": _pub()})
    assert r.status_code == 201, r.text
    assert r.json()["approval_status"] == "pending"
    peer = db.get(Peer, r.json()["device_id"])
    assert (peer.approval_status, peer.is_enabled) == ("pending", False)


def test_enroll_preapproved_default(client, db, admin, required):
    key = _enroll_key(client)
    r = client.post("/api/v1/client/enroll", json={"key": key, "hostname": "db-02", "public_key": _pub()})
    assert r.json()["approval_status"] == "approved"
    peer = db.get(Peer, r.json()["device_id"])
    assert (peer.approval_status, peer.is_enabled) == ("approved", True)
