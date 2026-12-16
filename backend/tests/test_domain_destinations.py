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
