"""Route failover between sites: a network with a backup site moves to it when the primary is
down and comes back when the primary is stable (docs/superpowers/specs/2026-12-15-failover-design.md)."""
import json
from datetime import datetime, timedelta

import pytest

from app.models.network import Network
from app.models.organization import Organization
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services import sync_service, wg_service
from tests.test_overlays import _as, _user

NOW = datetime(2026, 12, 15, 12, 0, 0)


@pytest.fixture
def hub(db, monkeypatch):
    applied = []
    monkeypatch.setattr(wg_service, "apply_config", lambda db: applied.append("wg"))
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: applied.append("perm"))
    cfg = ServerConfig(private_key="srv-priv", public_key="srv-pub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.example.com", dns="1.1.1.1")
    db.add(cfg)
    db.commit()
    return applied


def _site(db, name, ip, key, **kw):
    p = Peer(name=name, peer_type="branch_office", private_key="k", public_key=key, assigned_ip=ip, **kw)
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def lab(db, hub):
    a = _site(db, "Rosario", "100.169.0.5/32", "A=")
    b = _site(db, "Rosario-2", "100.169.0.6/32", "B=")
    net = Network(name="Planta", subnet="10.10.10.0/24", peer_id=a.id, backup_peer_id=b.id)
    db.add(net)
    db.commit()
    a.remote_subnets = json.dumps(["10.10.10.0/24"])
    db.commit()
    return type("Lab", (), dict(a=a, b=b, net=net, applied=hub))


@pytest.fixture
def admin(client, db, hub):
    user = _user(db, "root")
    _as(client, user)
    return user


# ── Task 1: API ──────────────────────────────────────────────────────────────

def test_set_and_show_the_backup_site(client, db, admin):
    a = _site(db, "Rosario", "100.169.0.5/32", "A=")
    b = _site(db, "Rosario-2", "100.169.0.6/32", "B=")
    r = client.post("/api/networks", json={"name": "Planta", "subnet": "10.10.10.0/24", "peer_id": a.id})
    assert r.status_code in (200, 201), r.text
    nid = r.json()["id"]
    r = client.patch(f"/api/networks/{nid}", json={"backup_peer_id": b.id})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["backup_peer_id"] == b.id and body["failover_from_peer_id"] is None and body["failover_at"] is None
    r = client.patch(f"/api/networks/{nid}", json={"backup_peer_id": None})
    assert r.json()["backup_peer_id"] is None


def test_backup_must_be_another_site_of_the_same_organization(client, db, admin):
    a = _site(db, "Rosario", "100.169.0.5/32", "A=")
    laptop = Peer(name="ana", peer_type="roadwarrior", private_key="k", public_key="L=", assigned_ip="100.169.0.9/32")
    other_org = Organization(name="Otra", slug="otra")
    db.add_all([laptop, other_org])
    db.commit()
    foreign = _site(db, "Ajeno", "100.169.0.7/32", "F=", org_id=other_org.id)
    nid = client.post("/api/networks", json={"name": "Planta", "subnet": "10.10.10.0/24", "peer_id": a.id}).json()["id"]
    for bad in (a.id, laptop.id, foreign.id, 9999):
        assert client.patch(f"/api/networks/{nid}", json={"backup_peer_id": bad}).status_code == 422, bad


def test_changing_the_gateway_during_failover_takes_it_as_the_new_primary(client, db, admin, lab):
    lab.net.peer_id, lab.net.failover_from_peer_id, lab.net.failover_at = lab.b.id, lab.a.id, NOW
    db.commit()
    c = _site(db, "Rosario-3", "100.169.0.8/32", "C=")
    r = client.patch(f"/api/networks/{lab.net.id}", json={"peer_id": c.id})
    assert r.status_code == 200, r.text
    assert r.json()["failover_from_peer_id"] is None and r.json()["failover_at"] is None


# ── Task 2: failover_service ─────────────────────────────────────────────────
from datetime import timezone  # noqa: E402

from app.models.audit import AuditLog  # noqa: E402
from app.services import alert_service, failover_service  # noqa: E402


def _st(at=NOW, **ages):
    """wg statuses: key → seconds since the last handshake at `at` (None = never)."""
    out = {}
    for key, age in ages.items():
        ts = 0 if age is None else int(at.replace(tzinfo=timezone.utc).timestamp()) - age
        out[f"{key}="] = wg_service.PeerStatus(f"{key}=", None, ts, 0, 0, False)
    return out


def _run(db, at=NOW, **ages):
    return failover_service.run_once(db, now=at, statuses=_st(at, **ages))


def _subnets(peer):
    return json.loads(peer.remote_subnets or "[]")


def test_moves_to_the_backup_when_the_primary_is_down(db, lab):
    assert _run(db, A=600, B=10) == [lab.net.id]
    db.refresh(lab.net)
    assert lab.net.peer_id == lab.b.id and lab.net.failover_from_peer_id == lab.a.id and lab.net.failover_at == NOW
    assert _subnets(lab.b) == ["10.10.10.0/24"] and _subnets(lab.a) == []
    assert "wg" in lab.applied
    audit = db.query(AuditLog).filter(AuditLog.action == "network.failover").one()
    assert json.loads(audit.details)["to"] == lab.b.id


def test_stays_when_the_primary_is_up(db, lab):
    assert _run(db, A=30, B=10) == [] and lab.applied == []


def test_does_nothing_when_both_are_down(db, lab):
    assert _run(db, A=600, B=None) == [] and _run(db, A=600, B=900) == []
    db.refresh(lab.net)
    assert lab.net.peer_id == lab.a.id and lab.applied == []


def test_a_disabled_primary_counts_as_down(db, lab):
    lab.a.is_enabled = False
    db.commit()
    assert _run(db, A=5, B=5) == [lab.net.id]


def test_comes_back_after_five_stable_minutes(db, lab):
    _run(db, A=600, B=10)
    lab.applied.clear()
    assert _run(db, at=NOW + timedelta(minutes=1), A=5, B=5) == []  # the primary is back: the clock starts
    assert _run(db, at=NOW + timedelta(minutes=5), A=5, B=5) == []  # 4 minutes: not yet
    assert lab.applied == []
    assert _run(db, at=NOW + timedelta(minutes=6), A=5, B=5) == [lab.net.id]
    db.refresh(lab.net)
    assert lab.net.peer_id == lab.a.id and lab.net.failover_from_peer_id is None and lab.net.failover_at is None
    assert _subnets(lab.a) == ["10.10.10.0/24"] and _subnets(lab.b) == []
    assert db.query(AuditLog).filter(AuditLog.action == "network.failback").count() == 1


def test_the_failback_clock_restarts_when_the_primary_drops_again(db, lab):
    _run(db, A=600, B=10)
    _run(db, at=NOW + timedelta(minutes=1), A=5, B=5)
    _run(db, at=NOW + timedelta(minutes=4), A=400, B=5)  # down again
    assert _run(db, at=NOW + timedelta(minutes=6), A=5, B=5) == []  # clock restarted at minute 6
    assert _run(db, at=NOW + timedelta(minutes=11), A=5, B=5) == [lab.net.id]


def test_comes_back_at_once_when_the_backup_drops(db, lab):
    _run(db, A=600, B=10)
    assert _run(db, at=NOW + timedelta(minutes=1), A=5, B=600) == [lab.net.id]
    db.refresh(lab.net)
    assert lab.net.peer_id == lab.a.id


def test_clearing_the_backup_during_failover_returns_when_the_primary_is_up(db, lab):
    _run(db, A=600, B=10)
    lab.net.backup_peer_id = None
    db.commit()
    assert _run(db, at=NOW + timedelta(minutes=1), A=600, B=10) == []
    assert _run(db, at=NOW + timedelta(minutes=2), A=5, B=10) == [lab.net.id]


def test_failover_alert_while_on_the_backup(db, lab):
    _run(db, A=600, B=10)
    state = alert_service.SystemState(now=NOW, failovers=failover_service.active(db))
    alerts = [a for a in alert_service.evaluate(state) if a.kind == "route_failover"]
    assert [a.key for a in alerts] == [f"route_failover:{lab.net.id}"]
    assert "Rosario-2" in alerts[0].message and "Rosario" in alerts[0].message and "Planta" in alerts[0].message
