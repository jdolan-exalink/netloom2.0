"""Split DNS: per-domain forwarding on the hub's internal DNS, optionally per group
(docs/superpowers/specs/2026-12-15-split-dns-design.md)."""
import socket
import threading

import pytest

from app import dns
from app.models.dns_forward import DnsForward
from app.models.group import PeerGroup, PeerGroupMember
from app.models.organization import Organization
from app.models.user import User
from app.models.user_group import UserGroup
from app.services import dns_service
from app.services.auth_service import create_access_token, hash_password
from tests.test_gateways_dns import _cfg, _peer, query, rcode


@pytest.fixture
def admin(client, db, monkeypatch):
    from app.services import wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    _cfg(db, dns_enabled=True)
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


# ── Task 1: API ──────────────────────────────────────────────────────────────

def test_forwards_crud_normalizes_the_domain(client, admin, db):
    g = PeerGroup(name="Soporte")
    db.add(g)
    db.commit()
    r = client.post("/api/dns/forwards", json={"domain": "Corp.Local.", "servers": ["10.10.10.53", "10.10.10.54"],
                                               "group_ids": [g.id]})
    assert r.status_code == 201, r.text
    fwd = r.json()
    assert fwd["domain"] == "corp.local" and fwd["servers"] == ["10.10.10.53", "10.10.10.54"]
    assert fwd["group_ids"] == [g.id] and fwd["enabled"] is True
    assert [f["domain"] for f in client.get("/api/dns/forwards").json()] == ["corp.local"]
    r = client.patch(f"/api/dns/forwards/{fwd['id']}", json={"enabled": False, "group_ids": []})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["group_ids"] == []
    assert client.delete(f"/api/dns/forwards/{fwd['id']}").status_code == 204
    assert client.get("/api/dns/forwards").json() == []


@pytest.mark.parametrize("body", [
    {"domain": "corp local", "servers": ["10.0.0.1"]},
    {"domain": "netloom", "servers": ["10.0.0.1"]},  # the VPN domain itself
    {"domain": "x.netloom", "servers": ["10.0.0.1"]},  # inside it
    {"domain": "corp.local", "servers": []},
    {"domain": "corp.local", "servers": ["dns.corp"]},
    {"domain": "corp.local", "servers": ["10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4"]},
    {"domain": "corp.local", "servers": ["10.0.0.1"], "group_ids": [9999]},
])
def test_forward_validation(client, admin, body):
    assert client.post("/api/dns/forwards", json=body).status_code == 422


def test_duplicate_domain_is_a_conflict(client, admin):
    assert client.post("/api/dns/forwards", json={"domain": "corp.local", "servers": ["10.0.0.1"]}).status_code == 201
    assert client.post("/api/dns/forwards", json={"domain": "CORP.local", "servers": ["10.0.0.2"]}).status_code == 409


def test_groups_of_another_organization_are_rejected(client, admin, db):
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    g = PeerGroup(name="Ajeno", org_id=2)
    db.add(g)
    db.commit()
    r = client.post("/api/dns/forwards", json={"domain": "corp.local", "servers": ["10.0.0.1"], "group_ids": [g.id]})
    assert r.status_code == 422
