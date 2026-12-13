"""Resources: full IPs/CIDRs, port ranges, and how they become firewall rules."""
import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models.group import PeerGroup, PeerGroupMember, Policy
from app.models.ip_group import IpGroup, IpGroupEntry
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.schemas.ip_group import IpGroupEntryCreate
from app.schemas.network import NetworkCreate
from app.services import access_service, iptables_service, network_service
from app.services.auth_service import hash_password
from app.services.policy_compiler import compile_access, compile_allowed_cidrs


@pytest.fixture(autouse=True)
def no_iptables(monkeypatch):
    from app.services import sync_service
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda db: None)


@pytest.fixture
def lab(db):
    db.add(ServerConfig(private_key="private", public_key="public", address="100.79.0.1/16", endpoint="vpn", firewall_enabled=True))
    network = Network(name="Planta", subnet="192.168.207.0/24")
    group = PeerGroup(name="Soporte")
    peer = Peer(name="Operador", peer_type="roadwarrior", private_key="private", public_key="public", assigned_ip="100.79.0.2/32")
    db.add_all([network, group, peer])
    db.flush()
    resource = IpGroup(name="Servidores", network_id=network.id)
    db.add(resource)
    db.flush()
    db.add_all([
        PeerGroupMember(peer_id=peer.id, group_id=group.id),
        Policy(source_group_id=group.id, dest_ip_group_id=resource.id, action="allow", direction="outbound"),
    ])
    db.commit()
    return dict(db=db, network=network, group=group, peer=peer, resource=resource)


def _login(client, db):
    db.add(User(username="admin", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False))
    db.commit()
    login = client.post("/api/auth/login", json={"username": "admin", "password": "secret123"})
    assert login.status_code == 200, login.text
    client.headers.update({"x-csrf-token": login.cookies.get("csrf_token")})


def test_entry_endpoint_accepts_a_plain_ip(client, lab):
    _login(client, lab["db"])
    r = client.post(f"/api/ip-groups/{lab['resource'].id}/entries", json={"ip_address": "192.168.207.5"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["ip_address"] == "192.168.207.5"
    assert body["port_label"] is None


def test_entry_endpoint_accepts_a_port_range(client, lab):
    _login(client, lab["db"])
    r = client.post(
        f"/api/ip-groups/{lab['resource'].id}/entries",
        json={"ip_address": "192.168.207.6", "protocol": "tcp", "port_start": 8000, "port_end": 8100},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["protocol"] == "tcp"
    assert (body["port_start"], body["port_end"]) == (8000, 8100)
    assert body["port_label"] == "tcp/8000-8100"


def test_entry_endpoint_rejects_bad_ports(client, lab):
    _login(client, lab["db"])
    r = client.post(
        f"/api/ip-groups/{lab['resource'].id}/entries",
        json={"ip_address": "192.168.207.7", "port_start": 70000, "port_end": 70001},
    )
    assert r.status_code == 422
    r = client.post(
        f"/api/ip-groups/{lab['resource'].id}/entries",
        json={"ip_address": "192.168.207.7", "port_start": 5432, "port_end": 5400},
    )
    assert r.status_code == 422


def test_entry_endpoint_rejects_duplicates(client, lab):
    _login(client, lab["db"])
    payload = {"ip_address": "192.168.207.8", "protocol": "tcp", "port_start": 443, "port_end": 443}
    assert client.post(f"/api/ip-groups/{lab['resource'].id}/entries", json=payload).status_code == 201
    r = client.post(f"/api/ip-groups/{lab['resource'].id}/entries", json=payload)
    assert r.status_code == 400


def test_full_ip_is_open_on_every_port_but_a_port_rule_is_not(db, lab):
    resource = lab["resource"]
    db.add_all([
        IpGroupEntry(ip_group_id=resource.id, ip_address="192.168.207.5"),
        IpGroupEntry(ip_group_id=resource.id, ip_address="192.168.207.6", protocol="tcp", port_start=5432, port_end=5432),
    ])
    db.commit()

    access = compile_access(db, lab["peer"].id, force_policies=True)
    assert "192.168.207.5/32" in access.full
    assert "192.168.207.6/32" not in access.full
    assert {(r.destination, r.protocol, r.port_start, r.port_end) for r in access.port_allow} == {
        ("192.168.207.6/32", "tcp", 5432, 5432)
    }
    # The "full" list only contains destinations open on every port.
    assert compile_allowed_cidrs(db, lab["peer"].id, force_policies=True) == ["192.168.207.5/32"]
    assert access.reachable == {"192.168.207.5/32", "192.168.207.6/32"}


def test_a_resource_deny_blocks_the_whole_destination(db, lab):
    db.add_all([
        IpGroupEntry(ip_group_id=lab["resource"].id, ip_address="192.168.207.5"),
        IpGroupEntry(ip_group_id=lab["resource"].id, ip_address="192.168.207.6", protocol="tcp", port_start=5432, port_end=5432),
    ])
    db.flush()
    db.add(Policy(source_group_id=lab["group"].id, dest_ip_group_id=lab["resource"].id, action="deny", direction="outbound"))
    db.commit()

    access = compile_access(db, lab["peer"].id, force_policies=True)
    assert access.full == set()
    assert access.port_allow == set()


def test_build_rules_emit_port_accepts(db, lab):
    db.add(IpGroupEntry(ip_group_id=lab["resource"].id, ip_address="192.168.207.6", protocol="tcp", port_start=5432, port_end=5432))
    db.commit()

    payload, permissions = iptables_service.build_rules(db, "eth0", "192.168.70.165")
    assert "-d 192.168.207.6/32 -p tcp --dport 5432 -j ACCEPT" in payload
    assert "192.168.207.6/32" in permissions[lab["peer"].assigned_ip]
    assert "-d 192.168.207.6/32 -j ACCEPT" not in payload


def test_access_check_reports_port_limited_access(db, lab):
    db.add(IpGroupEntry(ip_group_id=lab["resource"].id, ip_address="192.168.207.6", protocol="tcp", port_start=5432, port_end=5432))
    db.commit()

    result = access_service.check(db, lab["peer"].id, "192.168.207.6")
    assert result.allowed is True
    assert result.ports == ["192.168.207.6/32 tcp/5432"]
    assert [v.kind for v in result.via] == ["ip_rule"]


def test_new_network_gets_the_default_all_grant(db):
    network = network_service.create_network(db, NetworkCreate(name="Oficina", subnet="192.168.90.0/24"))
    from app.models.group import GroupNetworkAccess
    group = db.query(PeerGroup).filter_by(name="All").one()
    grant = db.query(GroupNetworkAccess).filter_by(group_id=group.id, network_id=network.id).one()
    assert grant.action == "allow"
    # Recreating the same grant is idempotent.
    network_service.create_network(db, NetworkCreate(name="Duplicada", subnet="192.168.91.0/24"))
    assert db.query(GroupNetworkAccess).filter_by(group_id=group.id).count() == 2


def test_entry_update_changes_the_port(client, lab):
    _login(client, lab["db"])
    created = client.post(
        f"/api/ip-groups/{lab['resource'].id}/entries",
        json={"ip_address": "192.168.207.9", "protocol": "tcp", "port_start": 5432, "port_end": 5432},
    ).json()
    r = client.patch(
        f"/api/ip-groups/{lab['resource'].id}/entries/{created['id']}",
        json={"port_start": 5433, "port_end": 5433},
    )
    assert r.status_code == 200, r.text
    assert r.json()["port_label"] == "tcp/5433"
