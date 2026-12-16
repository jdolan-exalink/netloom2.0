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
    cfg.posture_mode = "enforce"
    db.commit()
    _beat(client, device, GOOD)  # never evaluated (quarantined) -> ok: access changes
    assert len(applied) == 1 and _audits(db) == 1


def test_warn_mode_changes_do_not_reapply(client, db, cfg, device, applied):
    """In warn mode posture never changes access: a status change is audited, not applied."""
    cfg.posture_firewall = True
    db.commit()
    _beat(client, device, GOOD)
    _beat(client, device, {**GOOD, "firewall_enabled": False})
    assert applied == [] and _audits(db) == 2


def test_same_report_changes_nothing(client, db, cfg, device, applied):
    cfg.posture_mode = "enforce"
    db.commit()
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
    cfg.posture_mode = "enforce"
    db.commit()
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
    db.flush()  # no relationship orders it before the network: PostgreSQL checks the FK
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
                               "failures": [{"check": "firewall", "message": "El firewall del sistema está apagado"}],
                               "processes": []}  # no check asks for processes
    peer.posture_status = "ok"
    db.commit()
    body = client.get("/api/v1/client/config", headers=headers).json()
    assert body["interface"]["allowed_ips"] == ["0.0.0.0/0", "::/0"] and body["posture"]["quarantined"] is False


# --- Task 4: dashboard API and alerts ---------------------------------------------------------

@pytest.fixture
def admin(client, db, cfg):
    return _signed_in(client, db, "root", "admin")


def _signed_in(client, db, name, role):
    user = User(username=name, password_hash=hash_password("secret123"), is_admin=True, must_change_password=False,
                role=role, is_superadmin=True)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def test_posture_settings_round_trip(client, db, admin, applied):
    body = client.get("/api/system/posture").json()
    assert body["mode"] == "warn" and body["min_os"] == {} and not body["disk_encryption"]
    assert body["counts"] == {"ok": 0, "failing": 0, "unknown": 0} and body["would_quarantine"] == 0
    r = client.put("/api/system/posture", json={"mode": "enforce", "disk_encryption": True, "antivirus": True,
                                                "firewall": True, "min_os": {"windows": "10.0.19045"}})
    assert r.status_code == 200, r.text
    assert r.json()["min_os"] == {"windows": "10.0.19045"} and r.json()["mode"] == "enforce"


@pytest.mark.parametrize("bad", [{"mode": "block"}, {"min_os": {"amiga": "1"}}, {"min_os": {"windows": "11 beta"}}])
def test_settings_validation(client, db, admin, bad):
    assert client.put("/api/system/posture", json=bad).status_code == 422


def test_settings_change_reevaluates_devices(client, db, admin, lab, applied):
    lab.ana.posture_status = None
    lab.ana.posture_report, lab.ana.posture_reported_at = json.dumps(GOOD), datetime.utcnow()
    db.commit()
    lab.cfg.posture_mode = "warn"
    lab.cfg.posture_firewall = False
    db.commit()
    preview = client.get("/api/system/posture").json()
    assert preview["would_quarantine"] == 1  # ana: not evaluated yet counts as unknown; beto is ok
    r = client.put("/api/system/posture", json={"mode": "enforce", "disk_encryption": True})
    assert r.status_code == 200
    db.refresh(lab.ana)
    assert lab.ana.posture_status == "ok" and applied
    r = client.put("/api/system/posture", json={"firewall": True})
    db.refresh(lab.ana)
    assert lab.ana.posture_status == "ok"
    lab.ana.posture_report = json.dumps({**GOOD, "firewall_enabled": False})
    db.commit()
    client.put("/api/system/posture", json={"firewall": True})
    db.refresh(lab.ana)
    assert lab.ana.posture_status == "failing"
    from app.services.policy_compiler import compile_access
    assert compile_access(db, lab.ana.id).full == {UPDATES}


def test_exempt_device_leaves_quarantine(client, db, admin, lab, applied):
    r = client.put(f"/api/peers/{lab.ana.id}/posture-exempt", json={"exempt": True})
    assert r.status_code == 200, r.text
    assert r.json()["posture_exempt"] is True and r.json()["posture_quarantined"] is False
    assert applied
    peers = client.get("/api/peers").json()
    ana = next(p for p in (peers if isinstance(peers, list) else peers["items"]) if p["id"] == lab.ana.id)
    assert ana["posture_status"] == "failing" and ana["posture_exempt"] is True


def test_device_response_carries_posture(client, db, admin, lab):
    lab.ana.posture_report = json.dumps(GOOD)
    lab.ana.posture_failures = json.dumps([{"check": "firewall", "message": "x"}])
    db.commit()
    body = client.get(f"/api/peers/{lab.ana.id}").json()
    assert body["posture_status"] == "failing" and body["posture_quarantined"] is True
    assert body["posture_failures"] == [{"check": "firewall", "message": "x"}]
    assert body["posture_report"]["os"] == "windows"


def test_network_remediation_flag(client, db, admin, applied):
    r = client.post("/api/networks", json={"name": "WSUS", "subnet": "10.77.0.0/24", "remediation": True})
    assert r.status_code == 201, r.text
    assert r.json()["remediation"] is True
    r = client.patch(f"/api/networks/{r.json()['id']}", json={"remediation": False})
    assert r.status_code == 200 and r.json()["remediation"] is False


def test_alert_for_failing_device(db, lab):
    from app.services import alert_service
    opened, _ = alert_service.run_once(db)
    keys = {a.key for a in opened}
    assert f"device_posture:{lab.ana.id}" in keys and f"device_posture:{lab.beto.id}" not in keys
    lab.ana.posture_status = "ok"
    db.commit()
    _, resolved = alert_service.run_once(db)
    assert f"device_posture:{lab.ana.id}" in {a.key for a in resolved}


def test_exempt_devices_raise_no_alert(db, lab):
    from app.services import alert_service
    lab.ana.posture_exempt = True
    db.commit()
    opened, _ = alert_service.run_once(db)
    assert not any(a.key.startswith("device_posture") for a in opened)


def test_viewer_cannot_change_posture(client, db, cfg, lab):
    _signed_in(client, db, "mira", "viewer")
    assert client.get("/api/system/posture").status_code == 200
    assert client.put("/api/system/posture", json={"mode": "enforce"}).status_code == 403
    assert client.put(f"/api/peers/{lab.ana.id}/posture-exempt", json={"exempt": True}).status_code == 403



# --- Final review fixes -----------------------------------------------------------------------

def test_missing_os_fails_the_minimum(db):
    c = _cfg(posture_min_os=json.dumps({"windows": "10.0.19045"}))
    report = {k: v for k, v in GOOD.items() if k != "os"}
    status, failures = posture_service.evaluate(c, {**report, "os_version": "6.1"}, NOW, NOW)
    assert status == "failing" and failures[0]["check"] == "os_version" and "sin dato" in failures[0]["message"]


def test_same_report_is_not_rewritten_every_beat(client, db, cfg, device, monkeypatch):
    calls = []
    real = posture_service.refresh
    monkeypatch.setattr(posture_service, "refresh", lambda *a, **k: calls.append(1) or real(*a, **k))
    _beat(client, device, GOOD)
    peer = db.get(Peer, device[0])
    db.refresh(peer)
    first = peer.posture_reported_at
    _beat(client, device, GOOD)
    db.refresh(peer)
    assert peer.posture_reported_at == first and len(calls) == 1  # unchanged: no write, no evaluation
    peer.posture_reported_at = first - timedelta(hours=2)
    db.commit()
    _beat(client, device, GOOD)
    db.refresh(peer)
    assert peer.posture_reported_at > first  # refreshed well inside the 24 h window


def test_quarantine_keeps_the_configured_dns(db, lab):
    from app.services.iptables_service import build_rules
    from app.services.policy_compiler import compile_access, compile_client_allowed_ips
    lab.ana.dns = "192.168.207.53, corp.local"
    db.commit()
    assert compile_access(db, lab.ana.id).full == {UPDATES, "192.168.207.53/32"}
    assert "192.168.207.53/32" in compile_client_allowed_ips(db, lab.ana.id)
    lab.cfg.firewall_enabled = False
    db.commit()
    payload, _ = build_rules(db, "eth0", "203.0.113.1")
    assert "-s 100.169.0.11/32 -d 192.168.207.53/32 -j ACCEPT" in payload


def test_quarantine_changes_the_revision_even_without_route_changes(db, cfg):
    """No networks at all: the routes are the same in and out of quarantine, yet the app must
    hear about it."""
    from app.services import sync_service
    peer = Peer(name="solo", peer_type="roadwarrior", private_key="k", public_key="ks", assigned_ip="100.169.0.40/32",
                posture_status="ok")
    db.add(peer)
    db.commit()
    sync_service.refresh_revisions(db)
    cfg.posture_mode = "enforce"
    peer.posture_status = "failing"
    db.commit()
    assert peer.id in sync_service.refresh_revisions(db)
