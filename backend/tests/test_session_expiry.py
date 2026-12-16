"""Device session expiry: people's devices lose access N days after the last sign-in."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.peer import Peer
from app.models.refresh_token import RefreshToken
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import session_expiry_service as sx
from app.services.auth_service import create_access_token, hash_password

NOW = datetime(2026, 12, 16, 12, 0, 0)


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import iptables_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(iptables_service, "apply_iptables_rules", lambda *a, **k: None)


@pytest.fixture
def cfg(db):
    c = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn")
    db.add(c)
    db.commit()
    return c


@pytest.fixture
def applied(monkeypatch):
    from app.services import sync_service
    calls = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: calls.append(1))
    return calls


def _audits(db, action):
    from app.models.audit import AuditLog
    return db.query(AuditLog).filter(AuditLog.action == action).count()


def _person(**kw):
    owner = SimpleNamespace(auth_source=kw.pop("auth_source", "local"))
    base = dict(peer_type="roadwarrior", is_system=False, user_id=1, user=owner, session_expiry_exempt=False,
                session_started_at=NOW - timedelta(days=3), session_expired=False)
    return SimpleNamespace(**{**base, **kw})


def _cfg(days=7):
    return SimpleNamespace(session_expiry_days=days)


# --- Task 1: rules ------------------------------------------------------------------------------

def test_defaults_after_migration(db, cfg):
    db.refresh(cfg)
    assert cfg.session_expiry_days is None
    peer = Peer(name="x", peer_type="roadwarrior", private_key="k", public_key="kx", assigned_ip="100.169.0.9/32")
    db.add(peer)
    db.commit()
    db.refresh(peer)
    assert peer.session_expired is False and peer.session_expiry_exempt is False
    assert peer.session_started_at is not None  # a new device starts its clock when it is created


def test_applies_only_to_people_devices():
    assert sx.applies(_person())
    assert not sx.applies(_person(auth_source="machine"))  # joined with an enrollment key
    assert not sx.applies(_person(peer_type="branch_office"))
    assert not sx.applies(_person(peer_type="managed"))
    assert not sx.applies(_person(is_system=True))
    assert not sx.applies(_person(user_id=None, user=None))
    assert not sx.applies(_person(session_expiry_exempt=True))


def test_due_after_the_period_or_when_sign_in_was_requested():
    assert not sx.due(_cfg(7), _person(), NOW)
    assert sx.due(_cfg(2), _person(), NOW)
    assert sx.due(_cfg(3), _person(), NOW)  # exactly at the end of the period
    assert sx.due(_cfg(7), _person(session_started_at=None), NOW)
    assert not sx.due(_cfg(None), _person(session_started_at=None), NOW)  # off
    assert not sx.due(None, _person(session_started_at=None), NOW)
    assert not sx.due(_cfg(1), _person(auth_source="machine"), NOW)


def test_expired_follows_the_stored_state_while_on():
    assert sx.expired(_cfg(7), _person(session_expired=True))
    assert not sx.expired(_cfg(7), _person())
    assert not sx.expired(_cfg(None), _person(session_expired=True))
    assert not sx.expired(_cfg(7), _person(session_expired=True, session_expiry_exempt=True))


def test_expires_at():
    assert sx.expires_at(_cfg(7), _person()) == NOW + timedelta(days=4)
    assert sx.expires_at(_cfg(None), _person()) is None
    assert sx.expires_at(_cfg(7), _person(session_started_at=None)) is None


# --- Task 1: state ------------------------------------------------------------------------------

@pytest.fixture
def ana(db, cfg):
    user = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(user)
    db.commit()
    peer = Peer(name="ana@local", peer_type="roadwarrior", private_key="k", public_key="ka",
                assigned_ip="100.169.0.11/32", user_id=user.id, session_started_at=NOW - timedelta(days=10))
    db.add(peer)
    db.commit()
    return SimpleNamespace(user=user, peer=peer)


@pytest.fixture
def robot(db, cfg):
    user = User(username="srv-1", password_hash="!", auth_source="machine", must_change_password=False)
    db.add(user)
    db.commit()
    peer = Peer(name="srv-1", peer_type="roadwarrior", private_key="k", public_key="kr",
                assigned_ip="100.169.0.12/32", user_id=user.id, session_started_at=NOW - timedelta(days=400))
    db.add(peer)
    db.commit()
    return peer


def _client_token(db, user_id, audience="netloom-client"):
    row = RefreshToken(user_id=user_id, token_hash=f"h{audience}{user_id}", expires_at=NOW + timedelta(days=7),
                       audience=audience)
    db.add(row)
    db.commit()
    return row


def test_refresh_marks_audits_revokes_and_applies_once(db, cfg, ana, robot, applied):
    cfg.session_expiry_days = 7
    db.commit()
    client_token = _client_token(db, ana.user.id)
    client_token.device_key = "ka"  # bound to ana's device (a device-generated key)
    ana.peer.key_source = "client"
    db.commit()
    panel_token = _client_token(db, ana.user.id, audience="netloom-dashboard")
    assert sx.refresh(db, now=NOW) == [ana.peer.id]
    db.refresh(ana.peer)
    db.refresh(robot)
    assert ana.peer.session_expired is True and robot.session_expired is False
    assert _audits(db, "device.session_expired") == 1
    assert len(applied) == 1
    db.refresh(client_token)
    db.refresh(panel_token)
    assert client_token.revoked_at is not None and panel_token.revoked_at is None
    assert sx.refresh(db, now=NOW) == []  # nothing new: nothing re-applied
    assert len(applied) == 1


def test_turning_it_off_gives_access_back(db, cfg, ana, applied):
    cfg.session_expiry_days = 7
    db.commit()
    sx.refresh(db, now=NOW)
    cfg.session_expiry_days = None
    db.commit()
    assert sx.refresh(db, now=NOW) == [ana.peer.id]
    db.refresh(ana.peer)
    assert ana.peer.session_expired is False and len(applied) == 2


def test_enable_starts_the_clock_of_devices_without_a_session(db, cfg, ana, applied):
    ana.peer.session_started_at = None  # a device from before this version
    db.commit()
    sx.enable(db, 7, now=NOW)
    db.refresh(ana.peer)
    assert ana.peer.session_started_at == NOW and ana.peer.session_expired is False
    assert cfg.session_expiry_days == 7


def test_enable_keeps_a_requested_sign_in(db, cfg, ana, applied):
    cfg.session_expiry_days = 7
    db.commit()
    sx.require_login(db, ana.peer, now=NOW)
    sx.enable(db, 14, now=NOW)  # changing the period while on
    db.refresh(ana.peer)
    assert ana.peer.session_started_at is None and ana.peer.session_expired is True


def test_start_gives_access_back_at_once(db, cfg, ana, applied):
    cfg.session_expiry_days = 7
    db.commit()
    sx.refresh(db, now=NOW)
    sx.start(db, ana.peer, now=NOW)
    db.refresh(ana.peer)
    assert ana.peer.session_started_at == NOW and ana.peer.session_expired is False
    assert len(applied) == 2


def test_require_login_expires_now(db, cfg, ana, applied):
    cfg.session_expiry_days = 30
    db.commit()
    sx.refresh(db, now=NOW)
    db.refresh(ana.peer)
    assert ana.peer.session_expired is False
    sx.require_login(db, ana.peer, now=NOW)
    db.refresh(ana.peer)
    assert ana.peer.session_expired is True and ana.peer.session_started_at is None
    assert len(applied) == 1
    assert sx.refresh(db, now=NOW) == []  # stays expired until a sign-in


# --- Task 2: enforcement ------------------------------------------------------------------------

UPDATES, PLANTA = "192.168.50.0/24", "192.168.207.0/24"


@pytest.fixture
def lab(db, cfg, ana):
    from app.models.network import Network
    db.add_all([Network(name="Updates", subnet=UPDATES, remediation=True), Network(name="Planta", subnet=PLANTA)])
    beto = Peer(name="beto", peer_type="roadwarrior", private_key="k", public_key="kb", assigned_ip="100.169.0.13/32")
    db.add(beto)
    cfg.session_expiry_days = 7
    ana.peer.session_expired = True
    ana.peer.tunnel_mode = "full"
    db.commit()
    return SimpleNamespace(cfg=cfg, ana=ana.peer, beto=beto)


def test_expired_device_gets_no_access_firewall_on(db, lab):
    from app.services.policy_compiler import compile_access
    lab.cfg.firewall_enabled = True
    lab.cfg.posture_mode = "enforce"  # not even the remediation networks
    db.commit()
    access = compile_access(db, lab.ana.id)
    assert access.full == set() and not access.port_allow


def test_expired_device_gets_no_routes(db, lab):
    from app.services.policy_compiler import compile_client_allowed_ips
    assert compile_client_allowed_ips(db, lab.ana.id) == []
    lab.cfg.session_expiry_days = None
    db.commit()
    assert compile_client_allowed_ips(db, lab.ana.id) == ["0.0.0.0/0", "::/0"]


def test_expired_device_is_dropped_with_firewall_off(db, lab):
    from app.config import settings
    from app.services.iptables_service import build_rules
    payload, permissions = build_rules(db, "eth0", "203.0.113.1")
    lines = payload.splitlines()
    drop = next(i for i, l in enumerate(lines) if "-s 100.169.0.11/32 -j DROP" in l)
    general = next(i for i, l in enumerate(lines) if l.endswith(f"-i {settings.wg_interface} -j ACCEPT"))
    assert drop < general
    assert not any("-s 100.169.0.11/32 -d" in l and "FORWARD" in l for l in lines)
    assert permissions == {"100.169.0.11/32": set()}


def test_expired_device_has_no_mesh_links(db, lab):
    from datetime import timezone
    from app.services import mesh_service
    from app.services.wg_service import PeerStatus
    lab.cfg.mesh_enabled = True
    db.commit()
    now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
    for p, port in ((lab.ana, 51821), (lab.beto, 51822)):
        mesh_service.report_candidates(db, p, listen_port=port, local_endpoints=[f"192.168.1.{p.id}:{port}"], now=now)
    statuses = {k: PeerStatus(public_key=k, endpoint=f"203.0.113.{i}:4000{i}", last_handshake=1, rx_bytes=0,
                              tx_bytes=0, is_online=True) for i, k in enumerate(("ka", "kb"), 1)}
    assert mesh_service.peers_for(db, lab.ana, statuses, now=now) == []
    assert mesh_service.peers_for(db, lab.beto, statuses, now=now) == []
    lab.ana.session_expired = False
    db.commit()
    assert [p.name for p in mesh_service.peers_for(db, lab.beto, statuses, now=now)] == ["ana@local"]


def test_expiring_gives_a_new_revision(db, lab):
    from app.services.sync_service import refresh_revisions
    lab.ana.session_expired = False
    db.commit()
    refresh_revisions(db)
    db.refresh(lab.ana)
    before = lab.ana.config_revision
    lab.ana.session_expired = True
    db.commit()
    assert lab.ana.id in refresh_revisions(db)
    db.refresh(lab.ana)
    assert lab.ana.config_revision > before


# --- Task 3: client API -------------------------------------------------------------------------

@pytest.fixture
def person(db, cfg, applied):
    user = User(username="eva", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(user)
    cfg.session_expiry_days = 7
    db.commit()
    return user


def _login(client, **extra):
    r = client.post("/api/v1/client/login", json={"username": "eva", "password": "secreta123", **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _bearer(body):
    return {"Authorization": f"Bearer {body['access_token']}"}


def _age(db, peer_id, days):
    peer = db.get(Peer, peer_id)
    peer.session_started_at = datetime.utcnow() - timedelta(days=days)
    db.commit()
    return peer


def test_login_starts_the_session_and_refresh_does_not(client, db, person):
    body = _login(client)
    peer = _age(db, body["device_id"], 3)
    started = peer.session_started_at
    r = client.post("/api/v1/client/refresh", json={"refresh_token": body["refresh_token"]})
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert peer.session_started_at == started
    _login(client)
    db.refresh(peer)
    assert peer.session_started_at > started


def test_expired_session_refresh_is_401(client, db, person):
    body = _login(client)
    _age(db, body["device_id"], 8)
    r = client.post("/api/v1/client/refresh", json={"refresh_token": body["refresh_token"]})
    assert r.status_code == 401
    assert "sign in again" in r.json()["detail"]


def test_config_and_heartbeat_carry_the_flag(client, db, person, applied):
    body = _login(client)
    headers = _bearer(body)
    cfg_body = client.get("/api/v1/client/config", headers=headers).json()
    assert cfg_body["session_expired"] is False and cfg_body["session_expires_at"]
    assert cfg_body["interface"]["allowed_ips"]
    _age(db, body["device_id"], 8)
    beat = client.post("/api/v1/client/status", headers=headers,
                       json={"peer_id": body["device_id"], "tunnel_status": "connected"})
    assert beat.status_code == 200 and beat.json()["session_expired"] is True
    assert applied  # the heartbeat noticed and re-applied permissions
    cfg_body = client.get("/api/v1/client/config", headers=headers).json()
    assert cfg_body["session_expired"] is True and cfg_body["interface"]["allowed_ips"] == []
    version = client.get("/api/v1/client/config/version", headers=headers).json()
    assert version["session_expired"] is True


def test_signing_in_again_gives_access_back(client, db, person, applied):
    body = _login(client)
    _age(db, body["device_id"], 8)
    from app.services import session_expiry_service
    session_expiry_service.refresh(db)
    # the app is still connected (fresh heartbeat): the single-session 409 must not stop it
    peer = db.get(Peer, body["device_id"])
    peer.last_seen_at = datetime.utcnow()
    db.commit()
    again = _login(client)
    db.refresh(peer)
    assert peer.session_expired is False
    cfg_body = client.get("/api/v1/client/config", headers=_bearer(again)).json()
    assert cfg_body["session_expired"] is False and cfg_body["interface"]["allowed_ips"]


def test_sso_sign_in_starts_the_session(client, db, person):
    from app.models.client_sso_login import ClientSsoLogin
    from app.services import client_sso_service
    body = _login(client)
    peer = _age(db, body["device_id"], 8)
    db.add(ClientSsoLogin(id="L1", secret_hash=client_sso_service._hash("s"), state="c.L1", nonce="n",
                          verifier="v", user_code_hash="x", status="authenticated", user_id=person.id,
                          expires_at=datetime.utcnow() + timedelta(minutes=5)))
    db.commit()
    r = client.post("/api/v1/client/sso/poll", json={"login_id": "L1", "secret": "s"})
    assert r.status_code == 200, r.text
    db.refresh(peer)
    assert datetime.utcnow() - peer.session_started_at < timedelta(minutes=1)


def test_another_computer_does_not_renew_an_approved_device(client, db, person):
    import base64
    import os
    key_a = base64.b64encode(os.urandom(32)).decode()
    key_b = base64.b64encode(os.urandom(32)).decode()
    body = _login(client, public_key=key_a)
    peer = db.get(Peer, body["device_id"])
    from app.models.server_config import ServerConfig as SC
    db.query(SC).first().device_approval_required = True
    db.commit()
    peer = _age(db, peer.id, 3)
    started = peer.session_started_at
    r = client.post("/api/v1/client/login", json={"username": "eva", "password": "secreta123", "public_key": key_b})
    assert r.status_code == 200, r.text
    assert r.json()["approval_status"] == "pending"
    db.refresh(peer)
    assert peer.session_started_at == started
    _login(client, public_key=key_a)  # the approved device itself does
    db.refresh(peer)
    assert peer.session_started_at > started


def test_machines_never_expire(client, db, cfg, robot, applied):
    cfg.session_expiry_days = 1
    db.commit()
    from app.services import session_expiry_service
    assert session_expiry_service.refresh(db) == []


# --- Task 4: dashboard API ----------------------------------------------------------------------

@pytest.fixture
def admin(client, db, cfg):
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False,
                role="admin", is_superadmin=True)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def test_settings_round_trip(client, db, admin, ana, robot, applied):
    body = client.get("/api/system/session-expiry").json()
    assert body == {"days": None, "devices": 1, "expired": 0, "would_expire": 0}  # preview: 30 days
    assert client.get("/api/system/session-expiry?days=5").json()["would_expire"] == 1  # ana: 10 days ago
    r = client.put("/api/system/session-expiry", json={"days": 30})
    assert r.status_code == 200, r.text
    assert r.json()["days"] == 30 and r.json()["expired"] == 0
    assert _audits(db, "session_expiry.settings") == 1
    r = client.put("/api/system/session-expiry", json={"days": 5})
    assert r.json()["expired"] == 1 and applied
    r = client.put("/api/system/session-expiry", json={"days": None})
    assert r.json() == {"days": None, "devices": 1, "expired": 0, "would_expire": 0}


@pytest.mark.parametrize("bad", [{"days": 0}, {"days": 181}, {"days": "x"}])
def test_settings_validation(client, db, admin, bad):
    assert client.put("/api/system/session-expiry", json=bad).status_code == 422


def test_settings_need_an_admin(client, db, cfg):
    assert client.get("/api/system/session-expiry").status_code == 401


def test_device_response_carries_the_session(client, db, admin, ana):
    db.query(ServerConfig).first().session_expiry_days = 30
    db.commit()
    body = client.get(f"/api/peers/{ana.peer.id}").json()
    assert body["session_expiry_applies"] is True and body["session_expired"] is False
    assert body["session_expiry_exempt"] is False
    assert body["session_started_at"].endswith("+00:00") and body["session_expires_at"].endswith("+00:00")


def test_require_login_and_exempt(client, db, admin, ana, applied):
    r = client.post(f"/api/peers/{ana.peer.id}/require-login")
    assert r.status_code == 400  # the setting is off
    db.query(ServerConfig).first().session_expiry_days = 30
    db.commit()
    r = client.post(f"/api/peers/{ana.peer.id}/require-login")
    assert r.status_code == 200, r.text
    assert r.json()["session_expired"] is True and r.json()["session_expires_at"] is None
    assert _audits(db, "device.session_login_required") == 1
    r = client.put(f"/api/peers/{ana.peer.id}/session-expiry-exempt", json={"exempt": True})
    assert r.status_code == 200, r.text
    assert r.json()["session_expiry_exempt"] is True and r.json()["session_expired"] is False
    assert r.json()["session_expiry_applies"] is False
    assert _audits(db, "device.session_expiry_exempt") == 1
    assert client.post(f"/api/peers/{ana.peer.id}/require-login").status_code == 400  # exempt


def test_require_login_is_not_for_machines(client, db, admin, robot):
    db.query(ServerConfig).first().session_expiry_days = 30
    db.commit()
    assert client.post(f"/api/peers/{robot.id}/require-login").status_code == 400


def test_expiry_tells_the_app_over_the_events_socket(db, cfg, ana, applied, monkeypatch):
    from app.services import client_events
    sent = []
    monkeypatch.setattr(client_events, "emit", lambda db, type_, user_id, peer_id=None, **data:
                        sent.append((type_, user_id, peer_id, data)))
    cfg.session_expiry_days = 7
    db.commit()
    sx.refresh(db, now=NOW)
    assert sent == [("session_revoked", ana.user.id, ana.peer.id, {"reason": "session_expired"})]


# --- Review fixes -------------------------------------------------------------------------------

def _key():
    import base64
    import os
    return base64.b64encode(os.urandom(32)).decode()


def test_expiring_one_device_leaves_the_other_alone(client, db, person, applied, monkeypatch):
    """Two devices of one person: B expires, A keeps its refresh token, its socket and its access."""
    from app.services import client_events
    sent = []
    monkeypatch.setattr(client_events, "emit", lambda db, type_, user_id, peer_id=None, **data:
                        sent.append((type_, user_id, peer_id, data)))
    key_a, key_b = _key(), _key()
    body = _login(client, public_key=key_a)
    a = db.get(Peer, body["device_id"])
    b = Peer(name="eva-old", peer_type="roadwarrior", private_key="", key_source="client", public_key=key_b,
             assigned_ip="100.169.0.50/32", user_id=person.id, session_started_at=datetime.utcnow() - timedelta(days=30))
    db.add(b)
    db.commit()
    token_b = RefreshToken(user_id=person.id, token_hash="hb", expires_at=datetime.utcnow() + timedelta(days=7),
                           audience="netloom-client", device_key=key_b)
    db.add(token_b)
    db.commit()
    assert sx.refresh(db) == [b.id]
    db.refresh(token_b)
    assert token_b.revoked_at is not None
    assert sent == [("session_revoked", person.id, b.id, {"reason": "session_expired"})]
    r = client.post("/api/v1/client/refresh", json={"refresh_token": body["refresh_token"]})
    assert r.status_code == 200, r.text
    db.refresh(a)
    assert a.session_expired is False
    sx.require_login(db, b)  # an admin on the old device: A still fine
    r = client.post("/api/v1/client/refresh", json={"refresh_token": r.json()["refresh_token"]})
    assert r.status_code == 200, r.text


def test_tokens_without_a_device_key_are_not_revoked(db, cfg, ana, applied):
    cfg.session_expiry_days = 7
    db.commit()
    legacy = _client_token(db, ana.user.id)  # device_key NULL: cannot be tied to a device
    sx.refresh(db, now=NOW)
    db.refresh(legacy)
    db.refresh(ana.peer)
    assert ana.peer.session_expired is True and legacy.revoked_at is None


def test_disabled_or_pending_devices_neither_expire_nor_audit(db, cfg, ana, applied):
    cfg.session_expiry_days = 7
    ana.peer.is_enabled = False
    db.commit()
    assert sx.refresh(db, now=NOW) == []
    ana.peer.is_enabled = True
    ana.peer.approval_status = "pending"
    db.commit()
    assert sx.refresh(db, now=NOW) == [] and _audits(db, "device.session_expired") == 0


def test_a_sign_in_racing_the_expiry_wins(db, cfg, ana, applied):
    """The tick decided from a stale row; a sign-in committed meanwhile must not be re-expired."""
    cfg.session_expiry_days = 7
    db.commit()
    stale = db.get(Peer, ana.peer.id)
    from sqlalchemy import update
    db.execute(update(Peer).where(Peer.id == stale.id).values(session_started_at=NOW))  # the sign-in
    db.commit()
    from sqlalchemy.orm.attributes import set_committed_value
    set_committed_value(stale, "session_started_at", NOW - timedelta(days=10))  # what the tick still sees
    assert sx.refresh(db, [stale], now=NOW) == []
    db.expire_all()
    assert db.get(Peer, ana.peer.id).session_expired is False and _audits(db, "device.session_expired") == 0


def test_expired_device_gets_no_dns(client, db, person, applied):
    from app.models.dns_forward import DnsForward
    c = db.query(ServerConfig).first()
    c.dns_enabled = True
    db.add(DnsForward(domain="corp.local", servers="10.0.0.53"))
    db.commit()
    body = _login(client)
    headers = _bearer(body)
    ok = client.get("/api/v1/client/config", headers=headers).json()
    assert ok["interface"]["dns"] and ok["dns_routes"]
    _age(db, body["device_id"], 8)
    expired = client.get("/api/v1/client/config", headers=headers).json()
    assert expired["session_expired"] is True
    assert expired["interface"]["dns"] is None and expired["peer"]["dns"] is None and expired["dns_routes"] == []


def test_org_admin_cannot_touch_the_setting(client, db, cfg):
    user = User(username="orgadmin", password_hash=hash_password("secret123"), is_admin=True,
                must_change_password=False, role="admin", is_superadmin=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    assert client.get("/api/system/session-expiry").status_code == 403
    assert client.put("/api/system/session-expiry", json={"days": 7}).status_code == 403
