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
