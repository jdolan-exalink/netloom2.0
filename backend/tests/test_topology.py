"""GET /api/topology data: the map must show only what the firewall really applies."""
from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services.topology_service import build_topology
from app.services.wg_service import PeerStatus


def _server(db, firewall=True):
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16", endpoint="vpn.example.test", firewall_enabled=firewall))
    db.commit()


def _peer(db, name, key, ip, peer_type="roadwarrior", enabled=True):
    p = Peer(name=name, peer_type=peer_type, private_key="k", public_key=key, assigned_ip=ip, is_enabled=enabled)
    db.add(p)
    db.commit()
    return p


def _status(key, online=True):
    return PeerStatus(public_key=key, endpoint=None, last_handshake=1_700_000_000 if online else 0, rx_bytes=0, tx_bytes=0, is_online=online)


def _lab(db, firewall=True):
    _server(db, firewall)
    site = _peer(db, "Sucursal Rosario", "ksite", "100.169.0.30/32", peer_type="branch_office")
    lan = Network(name="LAN Rosario", subnet="192.168.10.0/24", peer_id=site.id)
    local = Network(name="LAN Central", subnet="10.1.1.0/24")
    db.add_all([lan, local])
    db.commit()
    ana = _peer(db, "ana-laptop", "kana", "100.169.0.11/32")
    off = _peer(db, "viejo", "kold", "100.169.0.12/32", enabled=False)
    soporte = PeerGroup(name="Soporte")
    db.add(soporte)
    db.commit()
    db.add_all([
        PeerGroupMember(peer_id=ana.id, group_id=soporte.id),
        PeerGroupMember(peer_id=off.id, group_id=soporte.id),
        GroupNetworkAccess(group_id=soporte.id, network_id=lan.id, action="allow"),
    ])
    db.commit()
    return dict(site=site, lan=lan, local=local, ana=ana, off=off, soporte=soporte)


def test_empty_install_has_only_the_server(db):
    _server(db)
    t = build_topology(db, {})
    assert t.server.endpoint == "vpn.example.test"
    assert t.sites == [] and t.devices == [] and t.networks == [] and t.groups == []


def test_sites_networks_devices_and_group_reach(db):
    lab = _lab(db)
    t = build_topology(db, {"kana": _status("kana"), "ksite": _status("ksite"), "kold": _status("kold")})

    assert [s.name for s in t.sites] == ["Sucursal Rosario"]
    assert t.sites[0].online is True
    assert t.sites[0].network_ids == [lab["lan"].id]

    nets = {n.name: n for n in t.networks}
    assert nets["LAN Rosario"].site_id == lab["site"].id
    assert nets["LAN Central"].site_id is None

    devs = {d.name: d for d in t.devices}
    assert set(devs) == {"ana-laptop", "viejo"}
    assert devs["ana-laptop"].online is True
    assert devs["ana-laptop"].reach == [lab["lan"].id]
    assert devs["viejo"].online is False  # disabled is never "up"

    g = t.groups[0]
    assert g.name == "Soporte"
    assert sorted(g.device_ids) == sorted([lab["ana"].id, lab["off"].id])
    assert g.reach == [lab["lan"].id]
    assert t.server.firewall_enabled is True


def test_firewall_disabled_means_everyone_reaches_everything(db):
    lab = _lab(db, firewall=False)
    t = build_topology(db, {})
    devs = {d.name: d for d in t.devices}
    assert sorted(devs["ana-laptop"].reach) == sorted([lab["lan"].id, lab["local"].id])
    assert t.server.firewall_enabled is False


def test_reach_counts_networks_split_by_compiler(db, monkeypatch):
    """An IP-group deny makes the compiler emit fragments of a network; the network is still reached."""
    lab = _lab(db)
    from app.services import topology_service
    from app.services.policy_compiler import AccessRules
    monkeypatch.setattr(topology_service, "compile_access", lambda db, pid: AccessRules(full={"192.168.10.0/25", "192.168.10.128/26"}))
    t = build_topology(db, {})
    assert {d.name: d.reach for d in t.devices}["ana-laptop"] == [lab["lan"].id]


def test_user_groups_count_as_membership(db):
    """The compiler also gives a device the groups of its owner (UserGroup)."""
    from app.models.user import User
    from app.models.user_group import UserGroup
    lab = _lab(db)
    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    lab["ana"].user_id = u.id
    admin = PeerGroup(name="Admin")
    db.add(admin)
    db.commit()
    db.add(UserGroup(user_id=u.id, group_id=admin.id))
    db.commit()
    t = build_topology(db, {})
    assert admin.id in {d.name: d.group_ids for d in t.devices}["ana-laptop"]


def test_topology_reports_mesh_links(db):
    from app.services import mesh_service
    lab = _lab(db)
    cfg = db.query(ServerConfig).first()
    cfg.mesh_enabled = True
    db.commit()
    mesh_service.record_status(lab["ana"].id, direct=[lab["off"].id], relayed=[])
    t = build_topology(db, {})
    assert t.mesh.enabled is True
    a, b = sorted((lab["ana"].id, lab["off"].id))
    assert [(l.a, l.b, l.state) for l in t.mesh.links] == [(a, b, "direct")]
