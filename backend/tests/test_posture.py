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
