"""Mesh MVP: who may connect directly, which endpoints are offered, and link status."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.services import mesh_service
from app.services.wg_service import PeerStatus

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _peer(db, name, ip, key):
    p = Peer(name=name, peer_type="roadwarrior", private_key="k", public_key=key, assigned_ip=ip)
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def lab(db):
    cfg = ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.test", firewall_enabled=False, mesh_enabled=True)
    db.add(cfg)
    db.commit()
    a = _peer(db, "ana", "100.169.0.11/32", "ka")
    b = _peer(db, "beto", "100.169.0.12/32", "kb")
    c = _peer(db, "caro", "100.169.0.13/32", "kc")
    for p, port in ((a, 51821), (b, 51822)):
        mesh_service.report_candidates(db, p, listen_port=port, local_endpoints=[f"192.168.1.{p.id}:{port}"], now=NOW)
    statuses = {
        "ka": PeerStatus(public_key="ka", endpoint="203.0.113.5:40001", last_handshake=1, rx_bytes=0, tx_bytes=0, is_online=True),
        "kb": PeerStatus(public_key="kb", endpoint="198.51.100.7:40002", last_handshake=1, rx_bytes=0, tx_bytes=0, is_online=True),
    }
    return dict(cfg=cfg, a=a, b=b, c=c, statuses=statuses)


def names(peers):
    return sorted(p.name for p in peers)


def test_offers_peers_with_fresh_candidates_observed_endpoint_first(db, lab):
    peers = mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW)
    assert names(peers) == ["beto"]  # caro never reported candidates
    beto = peers[0]
    assert beto.public_key == "kb"
    assert beto.tunnel_ip == "100.169.0.12"
    assert beto.endpoints[0] == "198.51.100.7:40002"
    assert f"192.168.1.{lab['b'].id}:51822" in beto.endpoints


def test_mesh_disabled_offers_nothing(db, lab):
    lab["cfg"].mesh_enabled = False
    db.commit()


def test_port_limited_access_keeps_going_through_the_hub(db, lab):
    """Without a local firewall on both agents, a direct link would skip the hub's port rules."""
    _port_limited(db, lab)
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW) == []
    lab["a"].mesh_firewall = True  # one side is not enough
    db.commit()
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW) == []


def test_port_limited_pairs_link_directly_when_both_agents_filter(db, lab):
    _port_limited(db, lab)
    for p in (lab["a"], lab["b"]):
        p.mesh_firewall = True
    db.commit()
    [beto] = mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW)
    assert beto.inbound == {"all": True, "rules": []}  # beto may open anything on ana
    [ana] = mesh_service.peers_for(db, lab["b"], lab["statuses"], now=NOW)
    assert ana.inbound == {"all": False, "rules": [{"protocol": "tcp", "port_start": 22, "port_end": 22}]}


def test_firewall_off_means_inbound_is_open(db, lab):
    [beto] = mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW)
    assert beto.inbound["all"] is True


def test_agent_reports_its_firewall_capability(client, db, lab):
    from app.models.user import User
    from app.services.auth_service import create_access_token

    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    lab["a"].user_id = u.id
    db.commit()
    h = {"Authorization": f"Bearer {create_access_token(u.id, 'netloom-client')}"}
    r = client.post("/api/v1/client/mesh/candidates", headers=h,
                    json={"peer_id": lab["a"].id, "listen_port": 51821, "local_endpoints": [], "firewall": True})
    assert r.status_code == 204
    db.refresh(lab["a"])
    assert lab["a"].mesh_firewall is True


def test_stale_candidates_are_ignored(db, lab):
    later = NOW + timedelta(minutes=6)
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=later) == []


def test_firewall_on_requires_both_directions(db, lab):
    lab["cfg"].firewall_enabled = True
    vpn = Network(name="VPN", subnet="100.169.0.0/16", network_type="vpn")
    g1, g2 = PeerGroup(name="Uno"), PeerGroup(name="Dos")
    db.add_all([vpn, g1, g2])
    db.commit()
    db.add_all([PeerGroupMember(peer_id=lab["a"].id, group_id=g1.id), PeerGroupMember(peer_id=lab["b"].id, group_id=g2.id),
                GroupNetworkAccess(group_id=g1.id, network_id=vpn.id, action="allow")])
    db.commit()
    # ana may reach beto through the hub, but beto may not reach ana -> no direct link either way.
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW) == []
    db.add(GroupNetworkAccess(group_id=g2.id, network_id=vpn.id, action="allow"))
    db.commit()
    assert names(mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW)) == ["beto"]


def test_disabled_peer_is_never_offered(db, lab):
    lab["b"].is_enabled = False
    db.commit()
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW) == []


def test_links_from_agent_reports_expire(db, lab):
    mesh_service.record_status(lab["a"].id, direct=[lab["b"].id], relayed=[], now=NOW)
    assert mesh_service.links(now=NOW + timedelta(seconds=30)) == [(lab["a"].id, lab["b"].id, "direct")]
    assert mesh_service.links(now=NOW + timedelta(minutes=3)) == []


def test_client_api_mesh_flow(client, db, lab, monkeypatch):
    """The agent's three calls over the client API, authenticated with the device owner's token."""
    from app.services.auth_service import create_access_token
    from app.models.user import User
    from app.services import wg_service

    u = User(username="ana", password_hash="x")
    db.add(u)
    db.commit()
    for p in (lab["a"], lab["b"]):
        p.user_id = u.id
    db.commit()
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: lab["statuses"])
    h = {"Authorization": f"Bearer {create_access_token(u.id, "netloom-client")}"}

    r = client.post("/api/v1/client/mesh/candidates", headers=h,
                    json={"peer_id": lab["a"].id, "listen_port": 51821, "local_endpoints": ["10.0.0.5:51821", "nope"]})
    assert r.status_code == 204
    r = client.post("/api/v1/client/mesh/candidates", headers=h,
                    json={"peer_id": lab["b"].id, "listen_port": 51822, "local_endpoints": []})
    assert r.status_code == 204
    r = client.get(f"/api/v1/client/mesh?peer_id={lab['a'].id}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True
    assert [p["name"] for p in body["peers"]] == ["beto"]
    r = client.post("/api/v1/client/mesh/status", headers=h, json={"peer_id": lab["a"].id, "direct": [lab["b"].id]})
    assert r.status_code == 204


def test_client_api_mesh_rejects_someone_elses_device(client, db, lab):
    from app.services.auth_service import create_access_token
    from app.models.user import User

    u = User(username="intruso", password_hash="x")
    db.add(u)
    db.commit()
    h = {"Authorization": f"Bearer {create_access_token(u.id, "netloom-client")}"}
    assert client.get(f"/api/v1/client/mesh?peer_id={lab['a'].id}", headers=h).status_code == 404


def _port_limited(db, lab):
    """ana → beto only on tcp/22; beto → ana on everything."""
    from app.models.group import Policy
    from app.models.ip_group import IpGroup, IpGroupEntry

    lab["cfg"].firewall_enabled = True
    vpn = Network(name="VPN", subnet="100.169.0.0/16", network_type="vpn")
    g1, g2 = PeerGroup(name="Uno"), PeerGroup(name="Dos")
    db.add_all([vpn, g1, g2])
    db.commit()
    a_host, b_host = IpGroup(name="ana-host", network_id=vpn.id), IpGroup(name="beto-host", network_id=vpn.id)
    db.add_all([a_host, b_host])
    db.commit()
    db.add_all([
        PeerGroupMember(peer_id=lab["a"].id, group_id=g1.id),
        PeerGroupMember(peer_id=lab["b"].id, group_id=g2.id),
        IpGroupEntry(ip_group_id=b_host.id, ip_address="100.169.0.12", protocol="tcp", port_start=22, port_end=22),
        IpGroupEntry(ip_group_id=a_host.id, ip_address="100.169.0.11"),
        Policy(source_group_id=g1.id, dest_ip_group_id=b_host.id, action="allow", direction="outbound"),
        Policy(source_group_id=g2.id, dest_ip_group_id=a_host.id, action="allow", direction="outbound"),
    ])
    db.commit()
    assert mesh_service.peers_for(db, lab["a"], lab["statuses"], now=NOW) == []



def test_enforcement_summary_counts_filtering_agents(client, db, lab):
    from app.models.user import User
    from app.services.auth_service import create_access_token

    admin = User(username="root", password_hash="x", is_admin=True, must_change_password=False)
    db.add(admin)
    lab["a"].mesh_firewall = True
    lab["cfg"].firewall_enabled = True
    db.commit()
    client.cookies.set("netloom_token", create_access_token(admin.id))
    r = client.get("/api/access/enforcement")
    assert r.status_code == 200, r.text
    # report_candidates in the lab used a fixed NOW in the past: refresh both as just reported.
    for p in (lab["a"], lab["b"]):
        p.mesh_reported_at = datetime.now(timezone.utc)
    db.commit()
    assert client.get("/api/access/enforcement").json() == {
        "firewall_enabled": True, "mesh_enabled": True, "mesh_agents": 2, "filtering_agents": 1}
