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
    # The new computer's session gets nothing until approved; the old key still works in WireGuard.
    assert cfg["approval_status"] == "pending" and cfg["interface"]["allowed_ips"] == []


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


# --- Task 3: approve and reject from the dashboard, alert --------------------------------

def _pending_new(client, db, ana):
    db.query(ServerConfig).one().device_approval_required = True
    db.commit()
    assert _login(client, public_key=_pub()).status_code == 200
    return db.query(Peer).filter(Peer.user_id == ana.id).one()


def _pending_key(client, db):
    a, b = _pub(), _pub()
    peer = _approved_device(client, db, a)
    assert _login(client, public_key=b).json()["approval_status"] == "pending"
    db.refresh(peer)
    return peer, a, b


def _as_admin(client, admin):
    client.cookies.set("netloom_token", create_access_token(admin.id))


def test_approve_new_device_enables_it(client, db, admin, ana):
    peer = _pending_new(client, db, ana)
    _as_admin(client, admin)
    r = client.post(f"/api/peers/{peer.id}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["approval_status"] == "approved" and r.json()["is_enabled"] is True
    db.refresh(peer)
    assert (peer.approval_status, peer.is_enabled) == ("approved", True)


def test_approve_key_swaps_key_and_bumps_revision(client, db, admin, ana):
    peer, a, b = _pending_key(client, db)
    before = peer.config_revision or 0
    _as_admin(client, admin)
    r = client.post(f"/api/peers/{peer.id}/approve")
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key, peer.key_source) == (b, None, "client")
    assert peer.config_revision > before


def test_approve_key_clash_conflict(client, db, admin, ana):
    peer, a, b = _pending_key(client, db)
    # Someone else got key b meanwhile (e.g. set by hand).
    other = Peer(name="x", peer_type="roadwarrior", private_key="", public_key=b, assigned_ip="100.169.0.99/32")
    db.add(other)
    db.commit()
    _as_admin(client, admin)
    assert client.post(f"/api/peers/{peer.id}/approve").status_code == 409
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key) == (a, b)


def test_reject_key_keeps_old_key(client, db, admin, ana):
    peer, a, b = _pending_key(client, db)
    _as_admin(client, admin)
    r = client.post(f"/api/peers/{peer.id}/reject")
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key, peer.is_enabled) == (a, None, True)


def test_reject_new_device_deletes_it(client, db, admin, ana):
    peer = _pending_new(client, db, ana)
    pid = peer.id
    _as_admin(client, admin)
    r = client.post(f"/api/peers/{pid}/reject")
    assert r.status_code == 200 and r.json() == {"deleted": True}
    db.expire_all()
    assert db.get(Peer, pid) is None


def test_approve_nothing_pending_400(client, db, admin, ana):
    peer = _approved_device(client, db, _pub())
    _as_admin(client, admin)
    assert client.post(f"/api/peers/{peer.id}/approve").status_code == 400
    assert client.post(f"/api/peers/{peer.id}/reject").status_code == 400


def test_toggle_refuses_pending(client, db, admin, ana):
    peer = _pending_new(client, db, ana)
    _as_admin(client, admin)
    r = client.post(f"/api/peers/{peer.id}/toggle")
    assert r.status_code == 409
    db.refresh(peer)
    assert peer.is_enabled is False


def test_pending_survive_switch_off(client, db, admin, ana):
    peer = _pending_new(client, db, ana)
    db.query(ServerConfig).one().device_approval_required = False
    db.commit()
    assert _login(client).status_code == 200
    db.refresh(peer)
    assert peer.approval_status == "pending" and peer.is_enabled is False
    assert db.query(Peer).filter(Peer.user_id == ana.id).count() == 1
    _as_admin(client, admin)
    assert client.post(f"/api/peers/{peer.id}/approve").status_code == 200


def test_pending_alert_opens_and_closes(client, db, admin, ana, monkeypatch):
    from app.services import alert_service, wg_service
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})  # CI has no `wg` binary
    peer = _pending_new(client, db, ana)
    state = alert_service.collect_state(db)
    keys = {a.key for a in alert_service.evaluate(state)}
    assert f"device_pending:{peer.id}" in keys
    _as_admin(client, admin)
    client.post(f"/api/peers/{peer.id}/approve")
    keys = {a.key for a in alert_service.evaluate(alert_service.collect_state(db))}
    assert f"device_pending:{peer.id}" not in keys


def test_approval_is_org_scoped(client, db, admin, ana):
    from app.models.organization import Organization
    peer = _pending_new(client, db, ana)
    org = Organization(name="Otra", slug="otra")
    db.add(org)
    db.commit()
    other = User(username="otro", password_hash=hash_password("secret123"), is_admin=True, role="admin",
                 must_change_password=False, org_id=org.id, is_superadmin=False)
    db.add(other)
    db.commit()
    _as_admin(client, other)
    assert client.post(f"/api/peers/{peer.id}/approve").status_code == 404


def test_viewer_cannot_approve(client, db, admin, ana):
    peer = _pending_new(client, db, ana)
    viewer = User(username="mira", password_hash=hash_password("secret123"), is_admin=True, role="viewer",
                  must_change_password=False)
    db.add(viewer)
    db.commit()
    _as_admin(client, viewer)
    assert client.post(f"/api/peers/{peer.id}/approve").status_code == 403


# --- Final review fixes: sessions are tied to the device key -----------------------------

def test_login_without_key_refused_when_required(client, db, ana, required):
    r = _login(client)
    assert r.status_code == 400 and "public_key" in r.json()["detail"]
    assert db.query(Peer).filter(Peer.user_id == ana.id).count() == 0


def test_rotate_key_needs_the_approved_key_session(client, db, ana, required):
    a = _pub()
    peer = _approved_device(client, db, a)
    stranger = _login(client, public_key=_pub()).json()
    r = client.post("/api/v1/client/rotate-key", json={"public_key": _pub()}, headers=_bearer(stranger))
    assert r.status_code == 403
    db.refresh(peer)
    assert peer.public_key == a
    mine = _login(client, public_key=a).json()
    new = _pub()
    r = client.post("/api/v1/client/rotate-key", json={"public_key": new}, headers=_bearer(mine))
    assert r.status_code == 200, r.text
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}
    cfg = client.get("/api/v1/client/config", headers=fresh).json()
    assert cfg["approval_status"] == "approved" and cfg["interface"]["allowed_ips"]


def test_config_only_for_the_approved_key_session(client, db, ana, required):
    a = _pub()
    _approved_device(client, db, a)
    stranger = _login(client, public_key=_pub()).json()
    cfg = client.get("/api/v1/client/config", headers=_bearer(stranger)).json()
    assert cfg["approval_status"] == "pending"
    assert cfg["interface"]["allowed_ips"] == [] and cfg["peer"]["private_key"] is None
    assert client.get("/api/v1/client/config/version", headers=_bearer(stranger)).json()["approval_status"] == "pending"
    mine = _login(client, public_key=a).json()
    cfg = client.get("/api/v1/client/config", headers=_bearer(mine)).json()
    assert cfg["approval_status"] == "approved" and cfg["interface"]["allowed_ips"]


def test_server_key_device_never_hands_out_its_private_key(client, db, ana, required):
    db.query(ServerConfig).one().device_approval_required = False
    db.commit()
    assert _login(client).status_code == 200  # legacy: server-generated key
    peer = db.query(Peer).filter(Peer.user_id == ana.id).one()
    assert peer.key_source == "server"
    db.query(ServerConfig).one().device_approval_required = True
    db.commit()
    # Claiming the device's own (not secret) public key does not bind a session to it.
    assert _login(client, public_key=peer.public_key).status_code == 400
    stranger = _login(client, public_key=_pub()).json()
    cfg = client.get("/api/v1/client/config", headers=_bearer(stranger)).json()
    assert cfg["peer"]["private_key"] is None and cfg["interface"]["allowed_ips"] == []


def test_refresh_keeps_the_device_binding(client, db, ana, required):
    a = _pub()
    _approved_device(client, db, a)
    stranger = _login(client, public_key=_pub()).json()
    renewed = client.post("/api/v1/client/refresh", json={"refresh_token": stranger["refresh_token"]}).json()
    assert renewed["approval_status"] == "pending"
    cfg = client.get("/api/v1/client/config", headers=_bearer(renewed)).json()
    assert cfg["interface"]["allowed_ips"] == []
    mine = _login(client, public_key=a).json()
    renewed = client.post("/api/v1/client/refresh", json={"refresh_token": mine["refresh_token"]}).json()
    assert client.get("/api/v1/client/config", headers=_bearer(renewed)).json()["interface"]["allowed_ips"]


def test_pending_new_device_key_cannot_be_swapped(client, db, ana, required):
    a = _pub()
    assert _login(client, public_key=a).json()["approval_status"] == "pending"
    r = _login(client, public_key=_pub())
    assert r.status_code == 409
    peer = db.query(Peer).filter(Peer.user_id == ana.id).one()
    assert peer.public_key == a


def test_adopting_a_key_clears_a_stale_request(client, db, ana, required):
    a = _pub()
    peer = _approved_device(client, db, a)
    _login(client, public_key=_pub())  # someone asks
    db.query(ServerConfig).one().device_approval_required = False
    db.commit()
    n = _pub()
    assert _login(client, public_key=n).status_code == 200  # adopted directly: approval is off
    db.refresh(peer)
    assert (peer.public_key, peer.pending_public_key) == (n, None)


def test_rejected_device_can_ask_again(client, db, admin, ana):
    a = _pub()
    peer = _pending_new(client, db, ana)
    db.refresh(peer)
    client.cookies.set("netloom_token", create_access_token(admin.id))
    assert client.post(f"/api/peers/{peer.id}/reject").status_code == 200
    assert db.query(Peer).filter(Peer.id == peer.id).count() == 0  # the request is gone
    r = _login(client, public_key=a)
    assert r.status_code == 200 and r.json()["approval_status"] == "pending"


def test_key_clash_creates_no_device(client, db, ana, required):
    other = Peer(name="x", peer_type="roadwarrior", private_key="", public_key=_pub(), assigned_ip="100.169.0.99/32")
    db.add(other)
    db.commit()
    assert _login(client, public_key=other.public_key).status_code == 400
    assert db.query(Peer).filter(Peer.user_id == ana.id).count() == 0
