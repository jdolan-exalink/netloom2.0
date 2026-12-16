"""Resources with domain destinations (docs/DESTINOS-DOMINIO.md): validation, compiler, firewall,
client routes and DNS, API and "test an access". DNS resolution is never done here: the stored
IPs are written directly, as the leader's job would."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models.group import PeerGroup, PeerGroupMember, Policy
from app.models.ip_group import IpGroup, IpGroupDomain, IpGroupEntry
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.schemas.ip_group import IpGroupDomainCreate, normalize_domain
from tests.test_migrations import fresh_db  # noqa: F401  (fixture)


# ── Validation ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, expected", [
    ("intranet.empresa.com", "intranet.empresa.com"),
    ("  Intranet.Empresa.COM.  ", "intranet.empresa.com"),
    ("*.empresa.local", "*.empresa.local"),
    ("ñandú.com.ar", "xn--and-6ma2c.com.ar"),
    ("*.Bücher.de", "*.xn--bcher-kva.de"),
    ("a-b.c-d.example", "a-b.c-d.example"),
])
def test_domain_names_are_normalized(raw, expected):
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("raw", [
    "",
    "https://intranet.empresa.com",
    "intranet.empresa.com/login",
    "intranet.empresa.com:8443",
    "user@intranet.empresa.com",
    "intranet empresa.com",
    "intranet",  # a single label
    "*.local",  # a wildcard over a top-level domain
    "intranet.*.com",  # wildcard only as the first label
    "*intranet.empresa.com",
    "-bad.empresa.com",
    "bad-.empresa.com",
    "a..b.com",
    "under_score.empresa.com",
    "192.168.1.10",
    "10.10.300.1",  # neither an IP nor a name: no top-level domain is all digits
    "10.0.0.0/8",
    "::1",
    ("a" * 64) + ".com",  # label over 63
    ".".join(["abcdefghi"] * 26) + ".com",  # over 253
])
def test_bad_domain_names_are_rejected(raw):
    with pytest.raises(ValueError):
        normalize_domain(raw)


def test_domain_entry_schema_checks_ports_like_ip_entries():
    d = IpGroupDomainCreate(name="db.empresa.com", port_start=5432, port_end=5432)
    assert (d.protocol, d.port_start, d.port_end) == ("tcp", 5432, 5432)
    assert IpGroupDomainCreate(name="db.empresa.com", protocol="udp").protocol is None  # no port: all
    with pytest.raises(ValidationError):
        IpGroupDomainCreate(name="db.empresa.com", port_start=10, port_end=5)
    with pytest.raises(ValidationError):
        IpGroupDomainCreate(name="http://db.empresa.com")


def test_domain_model_reads_its_stored_ips(db):
    net = Network(name="Planta", subnet="10.10.10.0/24")
    db.add(net)
    db.flush()
    res = IpGroup(name="Intranet", network_id=net.id)
    db.add(res)
    db.flush()
    d = IpGroupDomain(ip_group_id=res.id, name="intranet.empresa.com",
                      resolved_ips=json.dumps(["10.10.10.5", "2001:db8::5"]))
    w = IpGroupDomain(ip_group_id=res.id, name="*.empresa.local")
    db.add_all([d, w])
    db.commit()
    assert d.ips == ["10.10.10.5", "2001:db8::5"]
    assert d.ipv4 == ["10.10.10.5"]
    assert not d.wildcard and w.wildcard
    assert w.ips == []
    assert [x.name for x in res.domains] == ["*.empresa.local", "intranet.empresa.com"]
    db.delete(res)
    db.commit()
    assert db.query(IpGroupDomain).count() == 0  # the resource takes its domains with it


def test_migration_creates_and_drops_the_table(fresh_db):
    from alembic import command
    from sqlalchemy import inspect

    url, cfg, connect = fresh_db
    command.upgrade(cfg, "d0a1e5000001")
    assert "ip_group_domains" in inspect(connect()).get_table_names()
    command.downgrade(cfg, "9057e0c40001")
    assert "ip_group_domains" not in inspect(connect()).get_table_names()
    command.upgrade(cfg, "d0a1e5000001")
    assert "ip_group_domains" in inspect(connect()).get_table_names()


# ── Compiler, firewall, client routes and DNS ───────────────────────────────

@pytest.fixture
def lab(db, monkeypatch):
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: None)
    db.add(ServerConfig(private_key="k", public_key="p", address="100.79.0.1/16", endpoint="vpn",
                        firewall_enabled=True, dns_enabled=True))
    net = Network(name="Planta", subnet="10.10.10.0/24")
    group = PeerGroup(name="Soporte")
    peer = Peer(name="Operador", peer_type="roadwarrior", private_key="k", public_key="p1", assigned_ip="100.79.0.2/32")
    other = Peer(name="Visita", peer_type="roadwarrior", private_key="k", public_key="p2", assigned_ip="100.79.0.3/32")
    db.add_all([net, group, peer, other])
    db.flush()
    res = IpGroup(name="Intranet", network_id=net.id)
    db.add(res)
    db.flush()
    exact = IpGroupDomain(ip_group_id=res.id, name="intranet.empresa.com",
                          resolved_ips=json.dumps(["10.10.10.5", "172.16.5.9", "2001:db8::5"]))
    wild = IpGroupDomain(ip_group_id=res.id, name="*.empresa.local")
    db.add_all([exact, wild,
                PeerGroupMember(peer_id=peer.id, group_id=group.id),
                Policy(source_group_id=group.id, dest_ip_group_id=res.id, action="allow", direction="outbound")])
    db.commit()
    return dict(db=db, net=net, group=group, peer=peer, other=other, res=res, exact=exact, wild=wild)


def test_compiler_opens_the_stored_ipv4_addresses_of_a_domain(lab):
    from app.services.policy_compiler import compile_access
    access = compile_access(lab["db"], lab["peer"].id)
    assert access.full == {"10.10.10.5/32", "172.16.5.9/32"}  # IPv6 is not applied; wildcards open nothing


def test_compiler_keeps_the_ports_of_a_domain(lab):
    from app.services.policy_compiler import compile_access
    db = lab["db"]
    lab["exact"].protocol, lab["exact"].port_start, lab["exact"].port_end = "tcp", 443, 443
    db.commit()
    access = compile_access(db, lab["peer"].id)
    assert access.full == set()
    assert access.port_labels == ["10.10.10.5/32 tcp/443", "172.16.5.9/32 tcp/443"]


def test_unresolved_domain_opens_nothing(lab):
    from app.services.policy_compiler import compile_access
    db = lab["db"]
    lab["exact"].resolved_ips = "[]"
    db.commit()
    assert compile_access(db, lab["peer"].id).full == set()


def test_deny_to_a_domain_resource_blocks_its_addresses(lab):
    from app.models.group import GroupNetworkAccess
    from app.services.policy_compiler import compile_access
    db = lab["db"]
    db.query(Policy).update({"action": "deny"})
    db.add(GroupNetworkAccess(group_id=lab["group"].id, network_id=lab["net"].id, action="allow"))
    db.commit()
    full = compile_access(db, lab["peer"].id).full
    assert "10.10.10.0/24" not in full
    assert not any(c == "10.10.10.5/32" for c in full)
    assert "10.10.10.4/32" in full or "10.10.10.0/30" in full  # the rest of the network stays open


def test_hub_firewall_gets_host_rules_and_never_a_name(lab):
    from app.services import iptables_service
    payload, _ = iptables_service.build_rules(lab["db"], "eth0", "203.0.113.1")
    assert "-s 100.79.0.2/32 -d 172.16.5.9/32 -j ACCEPT" in payload
    assert "-s 100.79.0.2/32 -d 10.10.10.5/32 -j ACCEPT" in payload
    assert "empresa" not in payload
    assert "2001:db8" not in payload


def test_client_routes_include_domain_hosts_outside_its_networks(lab):
    from app.services.policy_compiler import compile_client_allowed_ips
    db = lab["db"]
    routes = compile_client_allowed_ips(db, lab["peer"].id)
    assert "172.16.5.9/32" in routes
    assert "10.10.10.0/24" in routes and "10.10.10.5/32" not in routes  # already covered
    assert not any(":" in r for r in routes)
    assert "172.16.5.9/32" not in compile_client_allowed_ips(db, lab["other"].id)  # no access, no route


def test_client_routes_follow_the_rules_with_the_firewall_off(lab):
    from app.services.policy_compiler import compile_client_allowed_ips
    db = lab["db"]
    db.query(ServerConfig).update({"firewall_enabled": False})
    db.commit()
    assert "172.16.5.9/32" in compile_client_allowed_ips(db, lab["peer"].id)


def test_full_tunnel_routes_do_not_change(lab):
    from app.services.policy_compiler import compile_client_allowed_ips
    db = lab["db"]
    lab["peer"].tunnel_mode = "full"
    db.commit()
    assert compile_client_allowed_ips(db, lab["peer"].id) == ["0.0.0.0/0", "::/0"]


def test_devices_with_access_resolve_the_domains_through_the_hub(lab):
    from app.services import dns_service
    routes = dns_service.routes_for(lab["db"], lab["peer"])
    assert {"domain": "intranet.empresa.com", "servers": ["100.79.0.1"]} in routes
    assert {"domain": "empresa.local", "servers": ["100.79.0.1"]} in routes  # the wildcard's base
    assert dns_service.routes_for(lab["db"], lab["other"]) == []


def test_no_domain_dns_routes_while_the_internal_dns_is_off(lab):
    from app.services import dns_service
    db = lab["db"]
    db.query(ServerConfig).update({"dns_enabled": False})
    db.commit()
    assert dns_service.routes_for(db, lab["peer"]) == []


def test_a_split_dns_rule_for_the_same_domain_wins(lab):
    from app.models.dns_forward import DnsForward
    from app.services import dns_service
    db = lab["db"]
    db.add(DnsForward(org_id=1, domain="empresa.local", servers="10.10.10.53"))
    db.commit()
    routes = dns_service.routes_for(db, lab["peer"])
    assert [r for r in routes if r["domain"] == "empresa.local"] == [
        {"domain": "empresa.local", "servers": ["10.10.10.53"]}]


def test_client_config_carries_the_domain_routes_and_hosts(lab, client, monkeypatch):
    from app.models.user import User
    from app.models.user_group import UserGroup
    from app.services import wg_service
    from app.services.auth_service import hash_password
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    db = lab["db"]
    db.query(ServerConfig).update({"listen_port": 51820})
    ana = User(username="ana", password_hash=hash_password("secreta123"), must_change_password=False)
    db.add(ana)
    db.commit()
    db.add(UserGroup(user_id=ana.id, group_id=lab["group"].id))
    db.commit()
    s = client.post("/api/v1/client/login", json={"username": "ana", "password": "secreta123"})
    assert s.status_code == 200, s.text
    cfg = client.get("/api/v1/client/config", headers={"Authorization": f"Bearer {s.json()['access_token']}"}).json()
    assert {"domain": "intranet.empresa.com", "servers": ["100.79.0.1"]} in cfg["dns_routes"]
    assert "172.16.5.9/32" in cfg["interface"]["allowed_ips"]


def test_another_organizations_domains_never_apply(lab):
    from app.models.organization import Organization
    from app.services import dns_service
    from app.services.policy_compiler import compile_access
    db = lab["db"]
    org = Organization(name="Otra", slug="otra")
    db.add(org)
    db.flush()
    lab["res"].org_id = org.id  # a stray rule now points at another organization's resource
    db.commit()
    assert compile_access(db, lab["peer"].id).full == set()
    assert dns_service.routes_for(db, lab["peer"]) == []


# ── API ─────────────────────────────────────────────────────────────────────

def _signed_in(client, db, name="root", **kw):
    from app.models.user import User
    from app.services.auth_service import create_access_token, hash_password
    user = User(username=name, password_hash=hash_password("secret123"), is_admin=True, must_change_password=False,
                role="admin", **kw)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


@pytest.fixture
def api(client, lab, monkeypatch):
    from app.services import domain_service, sync_service
    applied = []
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: applied.append(True))
    monkeypatch.setattr(domain_service, "resolve_name",
                        lambda *a, **k: pytest.fail("a request handler must never resolve"))
    domain_service.reset_rate_limit()
    _signed_in(client, lab["db"], is_superadmin=True)
    return dict(lab, client=client, applied=applied)


def _audit(db, action):
    from app.models.audit import AuditLog
    return db.query(AuditLog).filter(AuditLog.action == action).all()


def test_add_a_domain_to_a_resource(api):
    from app.services import domain_service
    client, db, res = api["client"], api["db"], api["res"]
    domain_service.wake.clear()
    r = client.post(f"/api/ip-groups/{res.id}/domains",
                    json={"name": "Web.Empresa.com.", "protocol": "tcp", "port_start": 443, "port_end": 443, "label": "web"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["name"] == "web.empresa.com"
    assert body["wildcard"] is False
    assert body["port_label"] == "tcp/443"
    assert body["resolved_ips"] == [] and body["resolved_at"] is None and body["next_resolve_at"] is None
    assert domain_service.wake.is_set()  # the leader's job picks it up right away
    rows = _audit(db, "ip_group.domain.create")
    assert len(rows) == 1 and rows[0].target_type == "ip_group" and rows[0].target_id == res.id
    assert json.loads(rows[0].details)["name"] == "web.empresa.com"


def test_bad_or_repeated_domains_are_rejected(api):
    client, res = api["client"], api["res"]
    assert client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "https://x.empresa.com"}).status_code == 422
    assert client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "intranet.empresa.com"}).status_code == 400
    r = client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "pc.netloom"})
    assert r.status_code == 422 and "VPN" in r.json()["detail"]


def test_resource_lists_domains_with_their_resolution(api):
    client, db, exact = api["client"], api["db"], api["exact"]
    exact.resolved_at = datetime(2026, 12, 16, 11, 0, 0)
    exact.last_error = "SERVFAIL: el DNS no pudo resolverlo"
    db.commit()
    body = client.get("/api/ip-groups").json()[0]
    assert body["domain_count"] == 2 and body["entry_count"] == 0
    by_name = {d["name"]: d for d in body["domains"]}
    d = by_name["intranet.empresa.com"]
    assert d["resolved_ips"] == ["10.10.10.5", "172.16.5.9", "2001:db8::5"]
    assert d["resolved_at"].startswith("2026-12-16T11:00:00") and d["resolved_at"].endswith(("Z", "+00:00"))
    assert d["last_error"] == "SERVFAIL: el DNS no pudo resolverlo"
    assert by_name["*.empresa.local"]["wildcard"] is True


def test_delete_a_domain_reapplies_and_audits(api):
    client, db, res, exact = api["client"], api["db"], api["res"], api["exact"]
    r = client.delete(f"/api/ip-groups/{res.id}/domains/{exact.id}")
    assert r.status_code == 204
    assert db.query(IpGroupDomain).filter_by(id=exact.id).first() is None
    assert api["applied"] == [True]
    assert len(_audit(db, "ip_group.domain.delete")) == 1
    assert client.delete(f"/api/ip-groups/{res.id}/domains/{exact.id}").status_code == 404


def test_create_a_resource_with_domains(api):
    client, net = api["client"], api["net"]
    r = client.post("/api/ip-groups", json={"name": "Web", "network_id": net.id,
                                             "entries": [{"ip_address": "10.10.10.9"}],
                                             "domains": [{"name": "web.empresa.com"}, {"name": "*.web.empresa.com"}]})
    assert r.status_code == 201, r.text
    assert sorted(d["name"] for d in r.json()["domains"]) == ["*.web.empresa.com", "web.empresa.com"]
    r = client.post("/api/ip-groups", json={"name": "Web2", "network_id": net.id,
                                             "domains": [{"name": "a.empresa.com"}, {"name": "A.empresa.com"}]})
    assert r.status_code == 400


def test_resolve_now_queues_without_resolving_and_is_rate_limited(api):
    client, db, res, exact = api["client"], api["db"], api["res"], api["exact"]
    exact.next_resolve_at = datetime(2030, 1, 1)
    db.commit()
    r = client.post(f"/api/ip-groups/{res.id}/resolve")
    assert r.status_code == 202, r.text
    assert r.json() == {"queued": 1}
    db.refresh(exact)
    assert exact.next_resolve_at is None
    assert len(_audit(db, "ip_group.resolve")) == 1
    assert client.post(f"/api/ip-groups/{res.id}/resolve").status_code == 429


def test_domains_of_another_organization_are_out_of_reach(api):
    from app.models.organization import Organization
    client, db, res, exact = api["client"], api["db"], api["res"], api["exact"]
    org = Organization(name="Otra", slug="otra")
    db.add(org)
    db.commit()
    client.cookies.clear()
    _signed_in(client, db, "jefa", org_id=org.id, is_superadmin=False)
    assert client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "x.empresa.com"}).status_code == 404
    assert client.delete(f"/api/ip-groups/{res.id}/domains/{exact.id}").status_code == 404
    assert client.post(f"/api/ip-groups/{res.id}/resolve").status_code == 404
    r = client.post("/api/access/check", json={"peer_id": api["peer"].id, "ip": "intranet.empresa.com"})
    assert r.status_code == 404


# ── "Probar un acceso" with a domain ────────────────────────────────────────

def _check(api, dest, peer="peer"):
    r = api["client"].post("/api/access/check", json={"peer_id": api[peer].id, "ip": dest})
    assert r.status_code == 200, r.text
    return r.json()


def test_check_a_domain_uses_its_stored_addresses(api):
    body = _check(api, "Intranet.Empresa.com")
    assert body["allowed"] is True
    assert body["domain"] == "intranet.empresa.com"
    assert body["resolved_ips"] == ["10.10.10.5", "172.16.5.9", "2001:db8::5"]
    assert body["reason"] == "allowed"


def test_check_a_domain_without_access(api):
    body = _check(api, "intranet.empresa.com", peer="other")
    assert body["allowed"] is False
    assert body["domain"] == "intranet.empresa.com"


def test_check_an_unresolved_domain(api):
    db = api["db"]
    api["exact"].resolved_ips = "[]"
    db.commit()
    body = _check(api, "intranet.empresa.com")
    assert (body["allowed"], body["reason"]) == (False, "domain_unresolved")


def test_check_an_ipv6_only_domain(api):
    db = api["db"]
    api["exact"].resolved_ips = json.dumps(["2001:db8::5"])
    db.commit()
    body = _check(api, "intranet.empresa.com")
    assert (body["allowed"], body["reason"]) == (False, "domain_ipv6_only")


def test_check_a_name_under_a_wildcard(api):
    body = _check(api, "erp.empresa.local")
    assert (body["allowed"], body["reason"]) == (False, "domain_wildcard")
    assert body["domain"] == "erp.empresa.local"


def test_check_an_unknown_domain(api):
    body = _check(api, "nada.ejemplo.com")
    assert (body["allowed"], body["reason"]) == (False, "domain_unknown")


def test_check_rejects_something_that_is_neither_ip_nor_domain(api):
    r = api["client"].post("/api/access/check", json={"peer_id": api["peer"].id, "ip": "http://x/y"})
    assert r.status_code == 422


def test_check_a_domain_whose_addresses_are_partly_denied(api):
    """Allowed only if every stored address is: the result names the first blocked one."""
    db = api["db"]
    deny = IpGroup(name="Bloqueo", network_id=api["net"].id)
    db.add(deny)
    db.flush()
    db.add_all([IpGroupEntry(ip_group_id=deny.id, ip_address="172.16.5.9"),
                Policy(source_group_id=api["group"].id, dest_ip_group_id=deny.id, action="deny", direction="outbound")])
    db.commit()
    body = _check(api, "intranet.empresa.com")
    assert body["allowed"] is False
    assert body["blocked_ip"] == "172.16.5.9"


# ── Review fixes: routing, DNS choice and cost ──────────────────────────────

def test_a_resource_also_denied_gives_no_dns_route(lab):
    from app.services import dns_service
    db = lab["db"]
    blockers = PeerGroup(name="Bloqueados")
    db.add(blockers)
    db.flush()
    db.add_all([PeerGroupMember(peer_id=lab["peer"].id, group_id=blockers.id),
                Policy(source_group_id=blockers.id, dest_ip_group_id=lab["res"].id, action="deny", direction="outbound")])
    db.commit()
    assert dns_service.routes_for(db, lab["peer"]) == []


def test_the_endpoint_never_reaches_allowed_ips(lab):
    from app.services.policy_compiler import compile_client_allowed_ips
    db = lab["db"]
    db.query(ServerConfig).update({"endpoint": "172.16.5.9"})
    db.commit()
    assert "172.16.5.9/32" not in compile_client_allowed_ips(db, lab["peer"].id)


def test_a_forward_rule_covering_the_domain_is_enough(lab):
    from app.models.dns_forward import DnsForward
    from app.services import dns_service
    db = lab["db"]
    db.add(DnsForward(org_id=1, domain="empresa.com", servers="10.10.10.53"))
    db.commit()
    routes = dns_service.routes_for(db, lab["peer"])
    assert {"domain": "empresa.com", "servers": ["10.10.10.53"]} in routes
    assert not [r for r in routes if r["domain"] == "intranet.empresa.com"]  # covered by the rule (suffix)


def test_a_group_limited_rule_that_does_not_apply_leaves_the_hub(lab):
    from app.models.dns_forward import DnsForward
    from app.services import dns_service
    db = lab["db"]
    other = PeerGroup(name="Otros")
    db.add(other)
    db.flush()
    db.add(DnsForward(org_id=1, domain="empresa.com", servers="10.10.10.53", group_ids=f"[{other.id}]"))
    db.commit()
    routes = dns_service.routes_for(db, lab["peer"])
    assert {"domain": "intranet.empresa.com", "servers": ["100.79.0.1"]} in routes
    assert not [r for r in routes if r["domain"] == "empresa.com"]


def test_another_organization_on_wg0_routes_to_its_own_rule(lab):
    """wg0 applies only the Default organization's rules: an organization B device reaches its
    rule's servers directly, the same servers the hub's job resolved with."""
    from app.models.dns_forward import DnsForward
    from app.models.organization import Organization
    from app.services import dns_service
    db = lab["db"]
    org = Organization(name="B", slug="b")
    db.add(org)
    db.flush()
    for obj in (lab["net"], lab["group"], lab["peer"], lab["res"]):
        obj.org_id = org.id
    db.add(DnsForward(org_id=org.id, domain="empresa.com", servers="10.10.10.53"))
    db.commit()
    routes = dns_service.routes_for(db, lab["peer"])
    assert {"domain": "intranet.empresa.com", "servers": ["10.10.10.53"]} in routes
    assert {"domain": "empresa.local", "servers": ["100.79.0.1"]} in routes
    assert not [r for r in routes if r["domain"] == "empresa.com"]  # wg0 does not apply it


def test_config_compiles_once_for_routes_and_dns(lab, monkeypatch):
    from app.services import dns_service, policy_compiler
    db = lab["db"]
    calls = []
    real = policy_compiler.compile_access
    monkeypatch.setattr(policy_compiler, "compile_access", lambda *a, **k: calls.append(k) or real(*a, **k))
    access = policy_compiler.domain_access(db, lab["peer"])
    assert "172.16.5.9/32" in policy_compiler.compile_client_allowed_ips(db, lab["peer"].id, access=access)
    assert dns_service.routes_for(db, lab["peer"], access=access)
    assert calls == [{"force_policies": True, "quiet": True}]


def _count_queries(db, fn):
    from sqlalchemy import event
    n = [0]

    def count(*a, **k):
        n[0] += 1

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return n[0]


def test_domains_no_rule_points_at_cost_one_query(lab):
    """Refreshing every device's routes: without a rule towards a resource with domains, one extra
    query and no second compilation."""
    from app.services.policy_compiler import compile_client_allowed_ips
    db = lab["db"]
    peer_id = lab["other"].id
    db.query(Policy).delete()
    db.commit()
    with_domains = _count_queries(db, lambda: compile_client_allowed_ips(db, peer_id))
    db.query(IpGroupDomain).delete()
    db.commit()
    without = _count_queries(db, lambda: compile_client_allowed_ips(db, peer_id))
    assert with_domains - without <= 1


def test_forced_compile_does_not_warn(lab, caplog):
    import logging
    from app.services.policy_compiler import domain_access
    with caplog.at_level(logging.INFO, logger="app.services.policy_compiler"):
        domain_access(lab["db"], lab["other"])  # no access at all: would log "BLOCKED"
        domain_access(lab["db"], lab["peer"])
    assert "BLOCKED" not in caplog.text and "ALLOWED" not in caplog.text


def test_too_many_domains_in_an_organization(api, monkeypatch):
    from app.services import domain_service
    monkeypatch.setattr(domain_service, "MAX_DOMAINS_PER_ORG", 3)
    client, res, net = api["client"], api["res"], api["net"]
    assert client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "c.empresa.com"}).status_code == 201
    r = client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "d.empresa.com"})
    assert r.status_code == 422 and "3" in r.json()["detail"]
    r = client.post("/api/ip-groups", json={"name": "Web", "network_id": net.id, "domains": [{"name": "e.empresa.com"}]})
    assert r.status_code == 422


def test_trusting_private_answers_from_public_dns(api):
    from app.services import domain_service
    client, db, res, exact = api["client"], api["db"], api["res"], api["exact"]
    r = client.post(f"/api/ip-groups/{res.id}/domains", json={"name": "erp.empresa.com", "trust_public_private": True})
    assert r.status_code == 201 and r.json()["trust_public_private"] is True
    exact.next_resolve_at = datetime(2030, 1, 1)
    exact.seen_ips = json.dumps({"10.10.10.5": "2026-12-16T12:00:00"})
    db.commit()
    domain_service.wake.clear()
    r = client.patch(f"/api/ip-groups/{res.id}/domains/{exact.id}", json={"trust_public_private": True})
    assert r.status_code == 200 and r.json()["trust_public_private"] is True
    db.refresh(exact)
    assert exact.next_resolve_at is None and exact.seen == {} and domain_service.wake.is_set()
    assert len(_audit(db, "ip_group.domain.update")) == 1


def test_dropped_addresses_are_listed(api):
    client, db, exact = api["client"], api["db"], api["exact"]
    exact.dropped_ips = json.dumps([{"ip": "169.254.169.254", "reason": "link_local"}])
    db.commit()
    d = [x for x in client.get("/api/ip-groups").json()[0]["domains"] if x["name"] == "intranet.empresa.com"][0]
    assert d["dropped"] == [{"ip": "169.254.169.254", "reason": "link_local"}]


def test_check_with_the_firewall_off_follows_the_routes(api):
    db = api["db"]
    db.query(ServerConfig).update({"firewall_enabled": False})
    db.commit()
    assert _check(api, "intranet.empresa.com")["reason"] == "firewall_off"  # it has the routes
    body = _check(api, "intranet.empresa.com", peer="other")  # no rule: no route to 172.16.5.9
    assert (body["allowed"], body["reason"], body["blocked_ip"]) == (False, "domain_no_route", "172.16.5.9")
