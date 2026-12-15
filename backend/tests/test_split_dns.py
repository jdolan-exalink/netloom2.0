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


# ── Task 2: resolution on the hub ────────────────────────────────────────────

def _zone(*forwards):
    return dns_service.Zone("netloom", {"hub.netloom": ["100.169.0.1"]}, forwards=tuple(forwards))


def _fwd(domain, servers, ips=None):
    return dns_service.Forward(domain, tuple(servers), None if ips is None else frozenset(ips))


def test_forward_for_picks_the_longest_domain_that_applies():
    z = _zone(_fwd("corp.local", ["10.0.0.53"]), _fwd("ventas.corp.local", ["10.0.1.53"], {"100.169.0.12"}))
    assert dns_service.forward_for(z, "x.corp.local", "100.169.0.99") == ["10.0.0.53"]
    assert dns_service.forward_for(z, "corp.local", "100.169.0.99") == ["10.0.0.53"]
    assert dns_service.forward_for(z, "a.ventas.corp.local", "100.169.0.12") == ["10.0.1.53"]
    # not in the group: the broader rule still applies
    assert dns_service.forward_for(z, "a.ventas.corp.local", "100.169.0.99") == ["10.0.0.53"]
    assert dns_service.forward_for(z, "notcorp.local", "100.169.0.12") is None
    assert dns_service.forward_for(z, "example.com", "100.169.0.12") is None


def test_the_zone_carries_the_rules_of_its_organization_with_group_members(db):
    _cfg(db, dns_enabled=True)
    ana = _peer(db, "ana", "100.169.0.12/32")
    beto = _peer(db, "beto", "100.169.0.13/32")
    owner = User(username="caro", password_hash="x")
    db.add(owner)
    db.commit()
    caro = _peer(db, "caro", "100.169.0.14/32", user_id=owner.id)
    soporte = PeerGroup(name="Soporte")
    db.add(soporte)
    db.commit()
    db.add_all([PeerGroupMember(peer_id=ana.id, group_id=soporte.id), UserGroup(user_id=owner.id, group_id=soporte.id)])
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    db.add_all([
        DnsForward(domain="corp.local", servers="10.0.0.53", group_ids=f"[{soporte.id}]"),
        DnsForward(domain="todos.local", servers="10.0.0.54,10.0.0.55"),
        DnsForward(domain="pausado.local", servers="10.0.0.56", enabled=False),
        DnsForward(domain="ajeno.local", servers="10.0.0.57", org_id=2),
    ])
    db.commit()
    z = dns_service.build_zone(db)
    by = {f.domain: f for f in z.forwards}
    assert set(by) == {"corp.local", "todos.local"}
    assert by["corp.local"].peer_ips == frozenset({"100.169.0.12", "100.169.0.14"})  # ana (own) + caro (owner)
    assert by["todos.local"].peer_ips is None and by["todos.local"].servers == ("10.0.0.54", "10.0.0.55")
    assert "100.169.0.13" not in by["corp.local"].peer_ips and beto


def test_resolve_forwards_to_the_rule_servers_or_the_upstreams(monkeypatch):
    sent = []
    monkeypatch.setattr(dns, "forward", lambda msg, servers, **kw: sent.append(list(servers)) or b"reply")
    z = _zone(_fwd("corp.local", ["10.0.0.53"], {"100.169.0.12"}))
    assert dns.resolve(query("intranet.corp.local"), z, "100.169.0.12", lambda: ["1.1.1.1"]) == b"reply"
    assert dns.resolve(query("intranet.corp.local"), z, "100.169.0.99", lambda: ["1.1.1.1"]) == b"reply"
    assert dns.resolve(query("example.com"), z, "100.169.0.12", lambda: ["1.1.1.1"]) == b"reply"
    assert sent == [["10.0.0.53"], ["1.1.1.1"], ["1.1.1.1"]]
    assert rcode(dns.resolve(query("hub.netloom"), z, "100.169.0.12", lambda: [])) == 0  # zone answers first


def test_a_rule_whose_servers_do_not_answer_is_servfail_not_the_internet():
    """The rule's servers never fall back to the upstreams: internal names do not leak out."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))  # bound, never answers
    try:
        z = _zone(_fwd("corp.local", ["127.0.0.1"]))
        reply = dns.resolve(query("x.corp.local"), z, "100.169.0.12", lambda: ["127.0.0.1"], timeout=0.2, port=s.getsockname()[1])
        assert rcode(reply) == 2
    finally:
        s.close()


# ── Task 3: /config ──────────────────────────────────────────────────────────

def test_client_config_carries_the_rules_that_apply_to_the_device(client, db, monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)
    _cfg(db, dns_enabled=True)
    ana = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    soporte, ventas = PeerGroup(name="Soporte"), PeerGroup(name="Ventas")
    db.add_all([ana, soporte, ventas])
    db.commit()
    db.add(UserGroup(user_id=ana.id, group_id=soporte.id))
    db.add_all([
        DnsForward(domain="corp.local", servers="10.0.0.53", group_ids=f"[{soporte.id}]"),
        DnsForward(domain="ventas.local", servers="10.0.0.54", group_ids=f"[{ventas.id}]"),
        DnsForward(domain="todos.local", servers="10.0.0.55,10.0.0.56"),
        DnsForward(domain="pausado.local", servers="10.0.0.57", enabled=False),
    ])
    db.commit()
    s = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"}).json()
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {s['access_token']}"}).json()
    assert cfg["dns_routes"] == [
        {"domain": "corp.local", "servers": ["10.0.0.53"]},
        {"domain": "todos.local", "servers": ["10.0.0.55", "10.0.0.56"]},
    ]
