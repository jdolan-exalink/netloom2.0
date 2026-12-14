"""Device posture: devices report their security state, the hub quarantines those that fail."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import posture_service
from app.services.auth_service import create_access_token, hash_password

NOW = datetime(2026, 12, 14, 12, 0, 0)
GOOD = {"os": "windows", "os_version": "10.0.22631", "disk_encrypted": True,
        "antivirus_enabled": True, "antivirus_up_to_date": True, "firewall_enabled": True}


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


def _cfg(**kw):
    base = dict(posture_mode="warn", posture_disk_encryption=False, posture_antivirus=False,
                posture_firewall=False, posture_min_os=None)
    return SimpleNamespace(**{**base, **kw})


# --- Task 1: evaluation -----------------------------------------------------------------------

def test_defaults_after_migration(db, cfg):
    db.refresh(cfg)
    assert cfg.posture_mode == "warn" and not cfg.posture_disk_encryption
    assert not cfg.posture_antivirus and not cfg.posture_firewall and cfg.posture_min_os is None


def test_evaluate_ok_when_nothing_required():
    assert posture_service.evaluate(_cfg(), {"os": "windows"}, NOW, NOW) == ("ok", [])


def test_evaluate_lists_failures():
    c = _cfg(posture_disk_encryption=True, posture_antivirus=True, posture_firewall=True)
    status, failures = posture_service.evaluate(c, {**GOOD, "disk_encrypted": False, "antivirus_enabled": None}, NOW, NOW)
    assert status == "failing"
    assert [f["check"] for f in failures] == ["disk_encrypted", "antivirus"]
    assert "sin dato" in failures[1]["message"]


def test_antivirus_must_be_up_to_date():
    c = _cfg(posture_antivirus=True)
    status, failures = posture_service.evaluate(c, {**GOOD, "antivirus_up_to_date": False}, NOW, NOW)
    assert status == "failing" and failures[0]["check"] == "antivirus"


def test_min_os_compares_numerically():
    c = _cfg(posture_min_os=json.dumps({"windows": "10.0.19045"}))
    assert posture_service.evaluate(c, {**GOOD, "os_version": "10.0.9999"}, NOW, NOW)[0] == "failing"
    assert posture_service.evaluate(c, GOOD, NOW, NOW) == ("ok", [])
    assert posture_service.evaluate(c, {**GOOD, "os": "android", "os_version": "9"}, NOW, NOW) == ("ok", [])
    assert posture_service.evaluate(c, {**GOOD, "os_version": "Windows 11"}, NOW, NOW)[0] == "failing"
    assert posture_service.evaluate(c, {**GOOD, "os_version": None}, NOW, NOW)[0] == "failing"


def test_no_report_or_stale_is_unknown():
    assert posture_service.evaluate(_cfg(), None, None, NOW)[0] == "unknown"
    assert posture_service.evaluate(_cfg(), GOOD, NOW - timedelta(hours=25), NOW)[0] == "unknown"
    assert posture_service.evaluate(_cfg(), GOOD, NOW - timedelta(hours=23), NOW)[0] == "ok"


def test_quarantine_only_enforce_people_not_exempt():
    person = SimpleNamespace(peer_type="roadwarrior", posture_exempt=False, posture_status="failing")
    assert not posture_service.quarantined(_cfg(), person)
    enforce = _cfg(posture_mode="enforce")
    assert posture_service.quarantined(enforce, person)
    assert posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": None}))
    assert posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": "unknown"}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_status": "ok"}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "posture_exempt": True}))
    assert not posture_service.quarantined(enforce, SimpleNamespace(**{**vars(person), "peer_type": "branch_office"}))
    assert not posture_service.quarantined(None, person)


# --- Task 2: report in the heartbeat ----------------------------------------------------------

@pytest.fixture
def ana(db, cfg):
    user = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def device(client, ana):
    """Ana logged in from the app: (peer id, bearer headers)."""
    r = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"})
    assert r.status_code == 200, r.text
    return r.json()["device_id"], {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def applied(monkeypatch):
    from app.services import sync_service
    calls = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: calls.append(1))
    return calls


def _beat(client, device, posture=None):
    peer_id, headers = device
    body = {"peer_id": peer_id, "tunnel_status": "connected"}
    if posture is not None:
        body["posture"] = posture
    r = client.post("/api/v1/client/status", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r


def _audits(db, action="device.posture_changed"):
    from app.models.audit import AuditLog
    return db.query(AuditLog).filter(AuditLog.action == action).count()


def test_heartbeat_stores_report_and_status(client, db, cfg, device, applied):
    cfg.posture_disk_encryption = True
    db.commit()
    _beat(client, device, {**GOOD, "disk_encrypted": False})
    peer = db.get(Peer, device[0])
    db.refresh(peer)
    assert json.loads(peer.posture_report)["os_version"] == "10.0.22631"
    assert peer.posture_reported_at is not None and peer.posture_status == "failing"
    assert json.loads(peer.posture_failures)[0]["check"] == "disk_encrypted"


def test_change_applies_permissions_and_audits(client, db, cfg, device, applied):
    _beat(client, device, GOOD)
    assert len(applied) == 1 and _audits(db) == 1


def test_same_report_changes_nothing(client, db, cfg, device, applied):
    _beat(client, device, GOOD)
    _beat(client, device, GOOD)
    assert len(applied) == 1 and _audits(db) == 1


def test_heartbeat_without_posture_keeps_last_report(client, db, cfg, device, applied):
    _beat(client, device, GOOD)
    _beat(client, device)
    peer = db.get(Peer, device[0])
    db.refresh(peer)
    assert peer.posture_status == "ok" and peer.posture_report


def test_sweep_marks_stale_unknown(client, db, cfg, device, applied):
    _beat(client, device, GOOD)
    peer = db.get(Peer, device[0])
    peer.posture_reported_at = datetime.utcnow() - timedelta(hours=25)
    db.commit()
    posture_service.sweep(db)
    db.refresh(peer)
    assert peer.posture_status == "unknown" and len(applied) == 2


def test_bad_posture_values_are_refused(client, db, cfg, device):
    peer_id, headers = device
    r = client.post("/api/v1/client/status", headers=headers,
                    json={"peer_id": peer_id, "tunnel_status": "connected", "posture": {"os": "amiga"}})
    assert r.status_code == 422


def test_audit_records_each_device_previous_state(client, db, cfg, device, applied):
    from app.models.audit import AuditLog
    _beat(client, device, GOOD)
    cfg.posture_firewall = True
    db.commit()
    _beat(client, device, {**GOOD, "firewall_enabled": False})
    row = db.query(AuditLog).filter(AuditLog.action == "device.posture_changed").order_by(AuditLog.id.desc()).first()
    details = json.loads(row.details) if isinstance(row.details, str) else row.details
    assert details["from"] == "ok" and details["to"] == "failing" and details["failures"] == ["firewall"]


# --- Task 3: quarantine -----------------------------------------------------------------------

UPDATES, PLANTA, OTRA = "192.168.50.0/24", "192.168.207.0/24", "192.168.60.0/24"


@pytest.fixture
def lab(db, cfg):
    from app.models.network import Network
    from app.models.organization import Organization
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.add_all([Network(name="Updates", subnet=UPDATES, remediation=True),
                Network(name="Planta", subnet=PLANTA),
                Network(name="Otra-updates", subnet=OTRA, remediation=True, org_id=2)])
    cfg.posture_mode = "enforce"
    cfg.posture_firewall = True
    db.commit()
    ana = Peer(name="ana", peer_type="roadwarrior", private_key="k", public_key="ka", assigned_ip="100.169.0.11/32",
               posture_status="failing")
    beto = Peer(name="beto", peer_type="roadwarrior", private_key="k", public_key="kb", assigned_ip="100.169.0.12/32",
                posture_status="ok")
    db.add_all([ana, beto])
    db.commit()
    return SimpleNamespace(cfg=cfg, ana=ana, beto=beto)


def test_quarantine_limits_access_to_remediation(db, lab):
    from app.services.policy_compiler import compile_access
    lab.cfg.firewall_enabled = True
    db.commit()
    access = compile_access(db, lab.ana.id)
    assert access.full == {UPDATES} and not access.port_allow
    lab.cfg.posture_mode = "warn"
    db.commit()
    assert compile_access(db, lab.ana.id).full != {UPDATES}  # warn only marks


def test_quarantine_rules_with_firewall_off(db, lab):
    from app.config import settings
    from app.services.iptables_service import build_rules
    lab.cfg.firewall_enabled = False
    db.commit()
    payload, permissions = build_rules(db, "eth0", "203.0.113.1")
    lines = payload.splitlines()
    iface = settings.wg_interface
    chain = [l for l in lines if "-s 100.169.0.11/32" in l and l.startswith("-A ") and "POSTROUTING" not in l]
    assert any(f"-d {UPDATES} -j ACCEPT" in l for l in chain), chain
    drop = next(i for i, l in enumerate(lines) if "-s 100.169.0.11/32 -j DROP" in l)
    general = next(i for i, l in enumerate(lines) if l.endswith(f"-i {iface} -j ACCEPT"))
    assert drop < general
    assert not any("-s 100.169.0.12/32" in l and "FORWARD" in l for l in lines)  # beto: nothing special
    assert permissions == {"100.169.0.11/32": {UPDATES}}


def test_remediation_networks_are_per_organization(db, lab):
    from app.services.policy_compiler import compile_access
    assert OTRA not in compile_access(db, lab.ana.id).full
    assert posture_service.remediation_cidrs(db, 2) == {OTRA}


def test_quarantined_device_has_no_mesh_links(db, lab):
    from app.services import mesh_service
    from app.services.wg_service import PeerStatus
    lab.cfg.mesh_enabled = True
    db.commit()
    now = datetime(2026, 12, 14, 12, 0, 0)
    from datetime import timezone
    now = now.replace(tzinfo=timezone.utc)
    for p, port in ((lab.ana, 51821), (lab.beto, 51822)):
        mesh_service.report_candidates(db, p, listen_port=port, local_endpoints=[f"192.168.1.{p.id}:{port}"], now=now)
    statuses = {k: PeerStatus(public_key=k, endpoint=f"203.0.113.{i}:4000{i}", last_handshake=1, rx_bytes=0,
                              tx_bytes=0, is_online=True) for i, k in enumerate(("ka", "kb"), 1)}
    assert mesh_service.peers_for(db, lab.ana, statuses, now=now) == []
    assert mesh_service.peers_for(db, lab.beto, statuses, now=now) == []
    lab.ana.posture_status = "ok"
    db.commit()
    assert [p.name for p in mesh_service.peers_for(db, lab.beto, statuses, now=now)] == ["ana"]


def test_config_reports_posture_and_routes(client, db, lab, ana):
    from app.models.network import Network  # noqa: F401
    r = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"})
    assert r.status_code == 200, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    peer = db.get(Peer, r.json()["device_id"])
    peer.tunnel_mode = "full"
    peer.posture_status, peer.posture_failures = "failing", json.dumps(
        [{"check": "firewall", "message": "El firewall del sistema está apagado"}])
    db.commit()
    body = client.get("/api/v1/client/config", headers=headers).json()
    assert UPDATES in body["interface"]["allowed_ips"] and PLANTA not in body["interface"]["allowed_ips"]
    assert "0.0.0.0/0" not in body["interface"]["allowed_ips"]  # in quarantine internet goes direct, to fix itself
    assert body["posture"] == {"status": "failing", "quarantined": True,
                               "failures": [{"check": "firewall", "message": "El firewall del sistema está apagado"}]}
    peer.posture_status = "ok"
    db.commit()
    body = client.get("/api/v1/client/config", headers=headers).json()
    assert body["interface"]["allowed_ips"] == ["0.0.0.0/0", "::/0"] and body["posture"]["quarantined"] is False
