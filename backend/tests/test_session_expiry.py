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
