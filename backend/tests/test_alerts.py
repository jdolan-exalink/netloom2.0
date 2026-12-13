"""Alert rules (pure evaluator with a fake clock), reconcile, routes, checklist and audit diffs."""
from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.dependencies import require_password_changed
from app.main import app
from app.models.alert import Alert
from app.models.audit import AuditLog
from app.models.group import PeerGroup
from app.models.peer import Peer
from app.models.user import User
from app.services import alert_service, backup_service, wg_service
from app.services.alert_service import DesiredAlert, PeerState, SystemState, evaluate, reconcile

NOW = datetime(2026, 12, 13, 12, 0, 0)


def kinds(alerts):
    return sorted(a.key for a in alerts)


def site(**kw):
    base = dict(id=5, name="Rosario", peer_type="branch_office", enabled=True)
    base.update(kw)
    return PeerState(**base)


# ─── evaluate() ──────────────────────────────────────────────────────────────


def test_quiet_system_has_no_alerts():
    assert evaluate(SystemState(now=NOW, wg_up=True, disk_free_ratio=0.5)) == []


def test_site_offline_after_five_minutes():
    assert evaluate(SystemState(now=NOW, peers=[site(last_handshake=NOW - timedelta(minutes=4))])) == []
    out = evaluate(SystemState(now=NOW, peers=[site(last_handshake=NOW - timedelta(minutes=6))]))
    assert kinds(out) == ["site_offline:5"]
    assert out[0].subject == "Rosario" and out[0].subject_id == 5 and out[0].severity == "warning"


def test_site_offline_ignores_disabled_never_connected_and_roadwarriors():
    old = NOW - timedelta(hours=3)
    state = SystemState(now=NOW, peers=[
        site(enabled=False, last_handshake=old),
        site(id=6, last_handshake=None),
        PeerState(id=7, name="laptop", peer_type="roadwarrior", enabled=True, last_handshake=old),
    ])
    assert evaluate(state) == []


def test_config_drift_after_grace_period():
    behind = dict(id=9, name="ana", peer_type="roadwarrior", enabled=True, config_revision=4, applied_revision=3)
    fresh = PeerState(**behind, revision_changed_at=NOW - timedelta(minutes=2))
    stale = PeerState(**behind, revision_changed_at=NOW - timedelta(minutes=30))
    assert evaluate(SystemState(now=NOW, peers=[fresh])) == []
    assert kinds(evaluate(SystemState(now=NOW, peers=[stale]))) == ["config_drift:9"]
    # Up to date, or never downloaded (pending by design): no drift.
    synced = PeerState(id=9, name="ana", peer_type="roadwarrior", enabled=True, config_revision=4, applied_revision=4)
    never = PeerState(id=9, name="ana", peer_type="roadwarrior", enabled=True, config_revision=4)
    assert evaluate(SystemState(now=NOW, peers=[synced, never])) == []
    downloaded = PeerState(id=9, name="ana", peer_type="roadwarrior", enabled=True, config_revision=4, downloaded=True)
    assert kinds(evaluate(SystemState(now=NOW, peers=[downloaded]))) == ["config_drift:9"]


def test_tls_expiry():
    soon = evaluate(SystemState(now=NOW, tls_cert_path="/c.crt", tls_not_after=NOW + timedelta(days=10)))
    assert kinds(soon) == ["tls_expiring"] and soon[0].severity == "warning"
    expired = evaluate(SystemState(now=NOW, tls_not_after=NOW - timedelta(days=1)))
    assert expired[0].severity == "critical"
    assert evaluate(SystemState(now=NOW, tls_not_after=NOW + timedelta(days=60))) == []


def test_disk_low():
    assert evaluate(SystemState(now=NOW, disk_free_ratio=0.11)) == []
    assert evaluate(SystemState(now=NOW, disk_free_ratio=0.08))[0].severity == "warning"
    assert evaluate(SystemState(now=NOW, disk_free_ratio=0.02))[0].severity == "critical"


def test_wireguard_down_and_apply_error():
    out = evaluate(SystemState(now=NOW, wg_up=False, apply_error="wg syncconf: boom"))
    assert kinds(out) == ["apply_error", "wg_down"]
    assert all(a.severity == "critical" for a in out)


def test_backup_age():
    assert evaluate(SystemState(now=NOW, last_backup_at=NOW - timedelta(days=2))) == []
    assert kinds(evaluate(SystemState(now=NOW, last_backup_at=NOW - timedelta(days=8)))) == ["backup_stale"]
    # Never backed up: only once the install is older than a week.
    assert evaluate(SystemState(now=NOW, installed_at=NOW - timedelta(days=1))) == []
    assert kinds(evaluate(SystemState(now=NOW, installed_at=NOW - timedelta(days=9)))) == ["backup_stale"]


# ─── reconcile() ─────────────────────────────────────────────────────────────


def test_reconcile_opens_keeps_and_resolves(db, monkeypatch):
    monkeypatch.setattr(settings, "alert_webhook_url", "")
    a = DesiredAlert(key="disk_low", kind="disk_low", severity="warning", message="8%")
    b = DesiredAlert(key="wg_down", kind="wg_down", severity="critical", message="down")

    opened, resolved = reconcile(db, [a, b], NOW)
    assert kinds(opened) == ["disk_low", "wg_down"] and resolved == []

    # Same conditions again: nothing new.
    opened, resolved = reconcile(db, [a, b], NOW + timedelta(minutes=1))
    assert opened == [] and resolved == []
    assert db.query(Alert).count() == 2

    # wg came back: resolved, disk still open.
    opened, resolved = reconcile(db, [a], NOW + timedelta(minutes=2))
    assert kinds(resolved) == ["wg_down"]
    assert resolved[0].resolved_at == NOW + timedelta(minutes=2)
    assert kinds(alert_service.open_alerts(db)) == ["disk_low"]

    # It fails again later: a new alert, the old one stays in history.
    opened, _ = reconcile(db, [a, b], NOW + timedelta(minutes=3))
    assert kinds(opened) == ["wg_down"]
    assert db.query(Alert).filter(Alert.key == "wg_down").count() == 2


def test_reconcile_escalation_clears_acknowledgement(db, monkeypatch):
    monkeypatch.setattr(settings, "alert_webhook_url", "")
    warn = DesiredAlert(key="disk_low", kind="disk_low", severity="warning", message="8%")
    (alert,), _ = reconcile(db, [warn], NOW)
    alert_service.acknowledge(db, alert, user_id=None, now=NOW)
    assert alert.acknowledged_at == NOW
    reconcile(db, [DesiredAlert(key="disk_low", kind="disk_low", severity="critical", message="2%")], NOW)
    db.refresh(alert)
    assert alert.severity == "critical" and alert.acknowledged_at is None and alert.message == "2%"


def test_webhook_is_posted_on_open_and_resolve(db, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "alert_webhook_url", "https://hooks.example.test/x")
    monkeypatch.setattr(alert_service, "_post", lambda url, payload: sent.append((url, payload)))

    class SyncThread:
        def __init__(self, target, args, daemon):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(alert_service.threading, "Thread", SyncThread)
    d = DesiredAlert(key="wg_down", kind="wg_down", severity="critical", message="down")
    reconcile(db, [d], NOW)
    reconcile(db, [], NOW)
    assert [p["event"] for _, p in sent] == ["opened", "resolved"]
    assert sent[0][0] == "https://hooks.example.test/x" and sent[0][1]["kind"] == "wg_down"


def test_run_once_collects_real_state(db, tmp_path, monkeypatch):
    """End to end without wg: a stale site from `wg show` opens an alert."""
    import time

    monkeypatch.setattr(settings, "alert_webhook_url", "")
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "netloom.db"))
    monkeypatch.setattr(settings, "tls_enabled", False)
    site_peer = Peer(name="Rosario", peer_type="branch_office", private_key="k", public_key="D=", assigned_ip="100.169.0.5/32")
    db.add(site_peer)
    db.commit()
    stale = int(time.time()) - 3600
    monkeypatch.setattr(wg_service, "get_peer_statuses",
                        lambda interface="": {"D=": wg_service.PeerStatus("D=", None, stale, 0, 0, False)})
    monkeypatch.setattr(wg_service, "is_interface_up", lambda: True)
    monkeypatch.setattr(wg_service, "last_apply_error", None)
    opened, _ = alert_service.run_once(db)
    assert kinds(opened) == [f"site_offline:{site_peer.id}"]


# ─── Routes ──────────────────────────────────────────────────────────────────


@pytest.fixture()
def admin(client, db):
    user = User(username="root", password_hash="x", is_admin=True)
    db.add(user)
    db.commit()
    app.dependency_overrides[require_password_changed] = lambda: user
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    yield user
    app.dependency_overrides.pop(require_password_changed, None)


def test_list_and_ack_routes(client, db, admin):
    db.add_all([
        Alert(key="wg_down", kind="wg_down", severity="critical", message="down", created_at=NOW),
        Alert(key="disk_low", kind="disk_low", severity="warning", message="8%", created_at=NOW - timedelta(hours=1),
              resolved_at=NOW),
    ])
    db.commit()
    open_ = client.get("/api/alerts").json()
    assert [a["kind"] for a in open_] == ["wg_down"]
    assert [a["kind"] for a in client.get("/api/alerts", params={"state": "all"}).json()] == ["wg_down", "disk_low"]
    assert client.get("/api/alerts", params={"state": "bogus"}).status_code == 422

    res = client.post(f"/api/alerts/{open_[0]['id']}/ack")
    assert res.status_code == 200, res.text
    assert res.json()["acknowledged_by"] == admin.id and res.json()["acknowledged_at"]
    assert client.post("/api/alerts/999/ack").status_code == 404


def test_alerts_require_admin(client):
    assert client.get("/api/alerts").status_code == 401


def test_setup_checklist(client, db, admin, tmp_path, monkeypatch):
    from app.models.server_config import ServerConfig

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "netloom.db"))
    monkeypatch.setattr(settings, "tls_enabled", True)
    monkeypatch.setattr(settings, "tls_cert_path", str(tmp_path / "missing.crt"))
    db.add(ServerConfig(private_key="k", public_key="p", address="100.169.0.1/16", endpoint="vpn.example.com"))
    db.commit()

    body = client.get("/api/setup/checklist").json()
    items = {i["id"]: i for i in body["items"]}
    assert list(items) == ["server", "site", "person", "device", "policy", "tls", "backup", "mesh"]
    assert not any(i["done"] for i in items.values())
    assert items["device"]["link"] == "/peers" and items["mesh"]["optional"] is True
    assert body == {**body, "done": 0, "total": 7}

    cfg = db.query(ServerConfig).first()
    cfg.endpoint = "vpn.acme.test"
    db.add(User(username="juan", password_hash="x"))
    db.add(Peer(name="laptop", peer_type="roadwarrior", private_key="k", public_key="A=", assigned_ip="100.169.0.2/32"))
    db.add(Peer(name="Rosario", peer_type="branch_office", private_key="k", public_key="B=", assigned_ip="100.169.0.3/32"))
    db.commit()
    (tmp_path / "missing.crt").write_text("cert")
    backup_service.mark_exported()

    items = {i["id"]: i["done"] for i in client.get("/api/setup/checklist").json()["items"]}
    assert items == {"server": True, "site": True, "person": True, "device": True, "policy": False,
                     "tls": True, "backup": True, "mesh": False}


# ─── Audit changes ───────────────────────────────────────────────────────────


def _last_audit(db, action):
    import json

    entry = db.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id.desc()).first()
    assert entry is not None, action
    return json.loads(entry.changes) if entry.changes else None


def test_peer_update_records_changes(client, db, admin):
    peer = Peer(name="amalia", peer_type="roadwarrior", tunnel_mode="split", private_key="R" * 43 + "=",
                public_key="L" * 43 + "=", assigned_ip="100.169.0.9/32")
    db.add(peer)
    db.commit()
    assert client.patch(f"/api/peers/{peer.id}", json={"name": "amalia-nb", "tunnel_mode": "full"}).status_code == 200
    assert _last_audit(db, "peer.update") == {
        "name": {"old": "amalia", "new": "amalia-nb"},
        "tunnel_mode": {"old": "split", "new": "full"},
    }
    entry = client.get("/api/audit").json()[0]
    assert entry["action"] == "peer.update" and '"tunnel_mode"' in entry["changes"]


def test_user_update_records_changes(client, db, admin):
    juan = User(username="juan", password_hash="x", email="a@x.test")
    db.add(juan)
    db.commit()
    res = client.patch(f"/api/v1/users/{juan.id}", json={"email": "b@x.test", "is_active": True})
    assert res.status_code == 200, res.text
    assert _last_audit(db, "user.update") == {"email": {"old": "a@x.test", "new": "b@x.test"}}


def test_server_config_update_records_changes(client, db, admin, monkeypatch):
    from app.models.server_config import ServerConfig

    monkeypatch.setattr(wg_service, "apply_config", lambda db: None)
    db.add(ServerConfig(private_key="k", public_key="p", address="100.169.0.1/16", endpoint="vpn.example.com"))
    db.commit()
    res = client.put("/api/system/server-config", json={"endpoint": "vpn.acme.test", "mtu": 1420})
    assert res.status_code == 200, res.text
    assert _last_audit(db, "server_config.update") == {"endpoint": {"old": "vpn.example.com", "new": "vpn.acme.test"}}


def test_policy_changes_are_audited(client, db, admin, monkeypatch):
    from app.services import sync_service

    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: None)
    a, b = PeerGroup(name="Soporte"), PeerGroup(name="Ventas")
    db.add_all([a, b])
    db.commit()
    created = client.post("/api/policies", json={"source_group_id": a.id, "dest_group_id": b.id})
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    assert _last_audit(db, "policy.create")["action"] == {"old": None, "new": "allow"}

    assert client.patch(f"/api/policies/{pid}", json={"action": "deny"}).status_code == 200
    assert _last_audit(db, "policy.update") == {"action": {"old": "allow", "new": "deny"}}

    assert client.delete(f"/api/policies/{pid}").status_code == 204
    assert _last_audit(db, "policy.delete")["action"] == {"old": "deny", "new": None}


def test_secrets_are_never_written_to_the_diff():
    from app.services.audit_service import diff

    assert diff({"ad_bind_password": "old", "x": 1}, {"ad_bind_password": "new", "x": 1}) == {
        "ad_bind_password": {"old": "••••", "new": "••••"},
    }
