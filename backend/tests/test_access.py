"""Accesos: matrix, atomic batch changes and the access checker."""
import pytest

from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.schemas.access import AccessChange
from app.services import access_service


@pytest.fixture
def lab(db, monkeypatch):
    calls = []
    monkeypatch.setattr(access_service, "apply_permission_changes", lambda db: calls.append(1))
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16", endpoint="vpn.test", firewall_enabled=True))
    site = Peer(name="Planta", peer_type="branch_office", private_key="k", public_key="ksite", assigned_ip="100.169.0.30/32")
    ana = Peer(name="ana-laptop", peer_type="roadwarrior", private_key="k", public_key="kana", assigned_ip="100.169.0.11/32")
    db.add_all([site, ana])
    db.commit()
    planta = Network(name="LAN Planta", subnet="10.10.10.0/24", peer_id=site.id)
    central = Network(name="Oficina Central", subnet="10.1.1.0/24")
    soporte, vacio = PeerGroup(name="Soporte"), PeerGroup(name="Vacío")
    db.add_all([planta, central, soporte, vacio])
    db.commit()
    db.add_all([
        PeerGroupMember(peer_id=ana.id, group_id=soporte.id),
        GroupNetworkAccess(group_id=soporte.id, network_id=planta.id, action="allow"),
    ])
    db.commit()
    return dict(ana=ana, planta=planta, central=central, soporte=soporte, vacio=vacio, calls=calls)


def test_matrix_lists_groups_networks_and_cells(db, lab):
    m = access_service.get_matrix(db)
    assert m.firewall_enabled is True
    assert {g.name: g.device_count for g in m.groups} == {"Soporte": 1, "Vacío": 0}
    nets = {n.name: n for n in m.networks}
    assert nets["LAN Planta"].site_name == "Planta"
    assert nets["Oficina Central"].site_name is None
    assert [(c.group_id, c.network_id, c.action) for c in m.cells] == [(lab["soporte"].id, lab["planta"].id, "allow")]


def test_changes_apply_atomically_and_once(db, lab):
    m = access_service.apply_changes(db, [
        AccessChange(group_id=lab["soporte"].id, network_id=lab["planta"].id, action="deny"),
        AccessChange(group_id=lab["soporte"].id, network_id=lab["central"].id, action="allow"),
        AccessChange(group_id=lab["vacio"].id, network_id=lab["central"].id, action="none"),
    ], user_id=None)
    cells = {(c.group_id, c.network_id): c.action for c in m.cells}
    assert cells == {(lab["soporte"].id, lab["planta"].id): "deny", (lab["soporte"].id, lab["central"].id): "allow"}
    assert lab["calls"] == [1]


def test_changes_with_unknown_network_write_nothing(db, lab):
    with pytest.raises(access_service.AccessError):
        access_service.apply_changes(db, [
            AccessChange(group_id=lab["soporte"].id, network_id=lab["central"].id, action="allow"),
            AccessChange(group_id=lab["soporte"].id, network_id=9999, action="allow"),
        ], user_id=None)
    rows = db.query(GroupNetworkAccess).all()
    assert [(r.network_id, r.action) for r in rows] == [(lab["planta"].id, "allow")]
    assert lab["calls"] == []


def test_check_allowed_via_group(db, lab):
    r = access_service.check(db, lab["ana"].id, "10.10.10.25")
    assert (r.allowed, r.reason, r.network_name) == (True, "allowed", "LAN Planta")
    assert [v.model_dump() for v in r.via] == [{"kind": "group", "name": "Soporte"}]


def test_check_no_rule_and_explicit_deny(db, lab):
    assert access_service.check(db, lab["ana"].id, "10.1.1.7").reason == "no_rule"
    db.add(GroupNetworkAccess(group_id=lab["soporte"].id, network_id=lab["central"].id, action="deny"))
    db.commit()
    r = access_service.check(db, lab["ana"].id, "10.1.1.7")
    assert (r.allowed, r.reason) == (False, "denied")


def test_check_ip_outside_every_network(db, lab):
    r = access_service.check(db, lab["ana"].id, "8.8.8.8")
    assert (r.allowed, r.reason, r.network_id) == (False, "no_network", None)


def test_check_with_firewall_off(db, lab):
    db.query(ServerConfig).first().firewall_enabled = False
    db.commit()
    r = access_service.check(db, lab["ana"].id, "10.1.1.7")
    assert (r.allowed, r.reason) == (True, "firewall_off")


def test_check_disabled_device(db, lab):
    lab["ana"].is_enabled = False
    db.commit()
    r = access_service.check(db, lab["ana"].id, "10.10.10.25")
    assert (r.allowed, r.reason) == (False, "disabled")


def test_check_uses_owner_groups_and_user_denies(db, lab):
    from app.models.user import User, UserNetworkAccess
    from app.models.user_group import UserGroup
    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    lab["ana"].user_id = u.id
    via_user = PeerGroup(name="Infra")
    db.add(via_user)
    db.commit()
    db.add_all([UserGroup(user_id=u.id, group_id=via_user.id),
                GroupNetworkAccess(group_id=via_user.id, network_id=lab["central"].id, action="allow")])
    db.commit()
    r = access_service.check(db, lab["ana"].id, "10.1.1.7")
    assert r.allowed is True
    assert [v.model_dump() for v in r.via] == [{"kind": "group", "name": "Infra"}]
    assert access_service.get_matrix(db).groups[0].name == "Infra"
    assert {g.name: g.device_count for g in access_service.get_matrix(db).groups}["Infra"] == 1

    db.add(UserNetworkAccess(user_id=u.id, network_id=lab["planta"].id, action="deny"))
    db.commit()
    r = access_service.check(db, lab["ana"].id, "10.10.10.25")
    assert (r.allowed, r.reason) == (False, "denied")
    assert [v.model_dump() for v in r.via] == [{"kind": "user", "name": "ana"}]
