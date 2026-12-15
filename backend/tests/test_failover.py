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
