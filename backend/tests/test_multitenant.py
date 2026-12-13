"""F14 multitenancy: organizations, scoping of every tenant router, superadmin context,
and the network-level guarantees (firewall compile, mesh, DNS) never crossing organizations."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.models.enrollment_key import EnrollmentKey
from app.models.group import GroupNetworkAccess, PeerGroup, PeerGroupMember, Policy
from app.models.ip_group import IpGroup, IpGroupEntry
from app.models.network import Network
from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.models.user_group import UserGroup
from app.services import mesh_service
from app.services.auth_service import create_access_token, hash_password
from app.services.policy_compiler import compile_access
from app.services.tenancy import ORG_HEADER

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_wireguard(monkeypatch):
    from app.services import sync_service, wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    from app.routers import topology
    from app.services import dashboard_service
    monkeypatch.setattr(dashboard_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(topology, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(sync_service, "apply_permission_changes", lambda *a, **k: None)


def _login(client, user):
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    client.headers.pop(ORG_HEADER, None)


def _user(db, name, org_id=DEFAULT_ORG_ID, superadmin=False, is_admin=True, role="admin"):
    u = User(username=name, password_hash=hash_password("secret123"), is_admin=is_admin, role=role,
             must_change_password=False, org_id=org_id, is_superadmin=superadmin)
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def world(client, db):
    """Default org with a superadmin; organizations A and B each with their own admin."""
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn.test"))
    db.commit()
    root = _user(db, "root", superadmin=True)
    _login(client, root)
    ids = {}
    for name in ("Acme", "Beta"):
        r = client.post("/api/organizations", json={"name": name})
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]
    a = _user(db, "admin-a", ids["Acme"])
    b = _user(db, "admin-b", ids["Beta"])
    return dict(root=root, a=a, b=b, org_a=ids["Acme"], org_b=ids["Beta"])


def _populate(client):
    """Create one object of every tenant kind as the logged-in org admin; return their ids."""
    out = {}
    r = client.post("/api/networks", json={"name": f"LAN-{_populate.n}", "subnet": f"10.{_populate.n}.0.0/24"})
    assert r.status_code == 201, r.text
    out["network"] = r.json()["id"]
    r = client.post("/api/groups", json={"name": "Soporte"})  # same name in both orgs: unique per org
    assert r.status_code == 201, r.text
    out["group"] = r.json()["id"]
    r = client.post("/api/ip-groups", json={"name": f"srv-{_populate.n}", "network_id": out["network"],
                                             "entries": [{"ip_address": f"10.{_populate.n}.0.5"}]})
    assert r.status_code == 201, r.text
    out["ip_group"] = r.json()["id"]
    r = client.post("/api/policies", json={"source_group_id": out["group"], "dest_ip_group_id": out["ip_group"],
                                            "direction": "outbound", "action": "allow"})
    assert r.status_code == 201, r.text
    out["policy"] = r.json()["id"]
    r = client.post("/api/peers/roadwarrior", json={"name": f"laptop-{_populate.n}", "device_type": "laptop"})
    assert r.status_code == 201, r.text
    out["peer"] = r.json()["id"]
    r = client.post("/api/peers/branch-office", json={"name": f"site-{_populate.n}", "device_type": "router",
                                                      "remote_subnets": [f"192.168.{_populate.n}.0/24"]})
    assert r.status_code == 201, r.text
    out["site"] = r.json()["id"]
    r = client.post("/api/enrollment-keys", json={"name": "srv"})
    assert r.status_code == 201, r.text
    out["key"] = r.json()["id"]
    r = client.post("/api/v1/users", json={"username": f"person{_populate.n}", "password": "secret123",
                                           "password_confirm": "secret123"})
    assert r.status_code == 201, r.text
    out["user"] = r.json()["id"]
    r = client.post("/api/routers", json={"peer_id": out["site"], "vendor": "mikrotik", "host": "10.9.9.9",
                                          "username": "admin", "secret": "pw"})
    assert r.status_code == 201, r.text
    out["router"] = r.json()["id"]
    _populate.n += 1
    return out


_populate.n = 21


@pytest.fixture
def populated(client, db, world):
    _populate.n = 21
    _login(client, world["a"])
    objs_a = _populate(client)
    _login(client, world["b"])
    objs_b = _populate(client)
    return dict(world, objs_a=objs_a, objs_b=objs_b)


# ── Organizations API ──────────────────────────────────────────────────────────

def test_default_org_exists_and_me_reports_org(client, db, world):
    assert db.get(Organization, DEFAULT_ORG_ID).slug == "default"
    _login(client, world["a"])
    me = client.get("/api/auth/me").json()
    assert me["org_id"] == world["org_a"] and me["org_name"] == "Acme" and me["is_superadmin"] is False
    _login(client, world["root"])
    me = client.get("/api/auth/me").json()
    assert me["org_id"] == DEFAULT_ORG_ID and me["is_superadmin"] is True


def test_org_crud_and_guards(client, db, world):
    # every organization gets its own "All" group
    assert db.query(PeerGroup).filter(PeerGroup.name == "All", PeerGroup.org_id == world["org_a"]).count() == 1
    r = client.get("/api/organizations")
    assert r.status_code == 200
    by_name = {o["name"]: o for o in r.json()}
    assert set(by_name) == {"Default", "Acme", "Beta"}
    assert by_name["Acme"]["slug"] == "acme" and by_name["Acme"]["user_count"] == 1
    assert client.post("/api/organizations", json={"name": "acme"}).status_code == 409
    r = client.patch(f"/api/organizations/{world['org_a']}", json={"description": "cliente"})
    assert r.status_code == 200 and r.json()["description"] == "cliente"
    assert client.delete(f"/api/organizations/{DEFAULT_ORG_ID}").status_code == 409
    r = client.delete(f"/api/organizations/{world['org_a']}")
    assert r.status_code == 409 and "usuario" in r.json()["detail"]
    empty = client.post("/api/organizations", json={"name": "Vacía", "slug": "vacia"}).json()
    assert client.delete(f"/api/organizations/{empty['id']}").status_code == 204
    assert db.get(Organization, empty["id"]) is None
    assert db.query(PeerGroup).filter(PeerGroup.org_id == empty["id"]).count() == 0
    # org admins cannot see or manage organizations
    _login(client, world["a"])
    assert client.get("/api/organizations").status_code == 403
    assert client.post("/api/organizations", json={"name": "Hack"}).status_code == 403


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/system/server-config"), ("GET", "/api/system/backup/info"), ("GET", "/api/system/sso"),
    ("GET", "/api/system/firewall"), ("PATCH", "/api/system/firewall"), ("GET", "/api/system/ad"),
    ("GET", "/api/organizations"), ("GET", "/api/routes"), ("PUT", "/api/dns"),
    ("POST", "/api/overlays"), ("PUT", "/api/gateways/exit"), ("GET", "/api/policies/firewall-rules"),
])
def test_system_endpoints_forbidden_for_org_admins(client, db, world, method, path):
    _login(client, world["a"])
    r = client.request(method, path, json={})
    assert r.status_code == 403, (path, r.status_code, r.text)


def test_superadmin_still_reaches_system_endpoints(client, db, world):
    assert client.get("/api/system/server-config").status_code == 200
    assert client.get("/api/system/firewall").status_code == 200


def test_metrics_need_a_superadmin_session(client, db, world):
    _login(client, world["a"])
    assert client.get("/metrics").status_code == 404


# ── Isolation of every tenant router ──────────────────────────────────────────

LISTS = {
    "network": "/api/networks", "group": "/api/groups", "ip_group": "/api/ip-groups", "policy": "/api/policies",
    "peer": "/api/peers", "key": "/api/enrollment-keys", "user": "/api/v1/users", "router": "/api/routers",
}
ITEMS = {
    "network": "/api/networks/{}", "group": "/api/groups/{}", "ip_group": "/api/ip-groups/{}",
    "peer": "/api/peers/{}", "user": "/api/v1/users/{}",
}
PATCHES = {
    "network": ("PATCH", "/api/networks/{}", {"description": "x"}),
    "group": ("PATCH", "/api/groups/{}", {"description": "x"}),
    "ip_group": ("PATCH", "/api/ip-groups/{}", {"description": "x"}),
    "policy": ("PATCH", "/api/policies/{}", {"action": "deny"}),
    "peer": ("PATCH", "/api/peers/{}", {"description": "x"}),
    "user": ("PATCH", "/api/v1/users/{}", {"email": "x@y.z"}),
    "router": ("PUT", "/api/routers/{}", {"vendor": "mikrotik", "host": "1.2.3.4", "username": "u"}),
}
DELETES = {
    "network": "/api/networks/{}", "group": "/api/groups/{}", "ip_group": "/api/ip-groups/{}",
    "policy": "/api/policies/{}", "peer": "/api/peers/{}", "key": "/api/enrollment-keys/{}",
    "router": "/api/routers/{}",
}


def _ids(rows):
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("overlays") or []
    return {r.get("id", r.get("peer_id")) for r in rows}


def test_lists_only_show_the_own_organization(client, db, populated):
    for who, mine, theirs in (("a", "objs_a", "objs_b"), ("b", "objs_b", "objs_a")):
        _login(client, populated[who])
        for kind, path in LISTS.items():
            r = client.get(path)
            assert r.status_code == 200, (kind, r.text)
            ids = _ids(r.json())
            assert populated[mine][kind] in ids, (who, kind)
            assert populated[theirs][kind] not in ids, (who, kind)
        # other scoped reads
        peers_status = {p["id"] for p in client.get("/api/dashboard/peers-status").json()}
        assert populated[theirs]["peer"] not in peers_status and populated[mine]["peer"] in peers_status
        topo = client.get("/api/topology").json()
        assert populated[theirs]["peer"] not in {d["id"] for d in topo["devices"]}
        assert populated[theirs]["network"] not in {n["id"] for n in topo["networks"]}
        matrix = client.get("/api/access/matrix").json()
        assert populated[theirs]["group"] not in {g["id"] for g in matrix["groups"]}
        overview = client.get("/api/sync/overview").json()
        assert populated[theirs]["peer"] not in {i["peer_id"] for i in overview["items"]}
        gw = client.get("/api/gateways").json()
        assert populated[theirs]["site"] not in {s["peer_id"] for s in gw["sites"]}
        assert client.get("/api/dashboard/stats").json()["total_peers"] == 2


def test_cross_org_get_update_delete_are_404(client, db, populated):
    _login(client, populated["b"])
    a = populated["objs_a"]
    for kind, path in ITEMS.items():
        assert client.get(path.format(a[kind])).status_code == 404, kind
    for kind, (method, path, body) in PATCHES.items():
        r = client.request(method, path.format(a[kind]), json=body)
        assert r.status_code == 404, (kind, r.status_code, r.text)
    for kind, path in DELETES.items():
        r = client.delete(path.format(a[kind]))
        assert r.status_code == 404, (kind, r.status_code, r.text)
    # sub-resources
    assert client.get(f"/api/peers/{a['peer']}/config").status_code == 404
    assert client.post(f"/api/peers/{a['peer']}/toggle").status_code == 404
    assert client.get(f"/api/groups/{a['group']}/members").status_code == 404
    assert client.post(f"/api/v1/users/{a['user']}/disable").status_code == 404
    assert client.post(f"/api/v1/users/{a['user']}/reset-password", json={"new_password": "x" * 10}).status_code == 404
    assert client.post("/api/access/check", json={"peer_id": a["peer"], "ip": "10.0.0.1"}).status_code == 404
    # nothing of A changed
    assert db.get(Peer, a["peer"]) is not None and db.get(Network, a["network"]).description is None
    assert db.get(Policy, a["policy"]).action == "allow"


def test_cross_org_references_are_rejected(client, db, populated):
    _login(client, populated["b"])
    a, b = populated["objs_a"], populated["objs_b"]
    r = client.post("/api/policies", json={"source_group_id": a["group"], "dest_group_id": a["group"],
                                            "direction": "both", "action": "allow"})
    assert r.status_code == 404
    r = client.post("/api/policies", json={"source_group_id": b["group"], "dest_ip_group_id": a["ip_group"],
                                            "direction": "outbound", "action": "allow"})
    assert r.status_code == 404
    assert client.post(f"/api/groups/{b['group']}/members", json={"peer_ids": [a["peer"]]}).status_code == 404
    assert client.post(f"/api/groups/{b['group']}/networks", json={"network_id": a["network"]}).status_code == 404
    assert client.post(f"/api/v1/users/{b['user']}/groups", json={"group_ids": [a["group"]]}).status_code == 400
    assert client.post(f"/api/v1/users/{b['user']}/networks",
                       json={"network_id": a["network"], "action": "allow"}).status_code == 404
    assert client.post(f"/api/peers/{b['peer']}/groups", json={"peer_ids": [a["group"]]}).status_code == 404
    r = client.post("/api/peers/roadwarrior", json={"name": "x", "device_type": "laptop", "group_ids": [a["group"]]})
    assert r.status_code == 400
    r = client.post("/api/peers/roadwarrior", json={"name": "y", "device_type": "laptop", "username": "person21"})
    assert r.status_code == 400  # person21 lives in org A
    r = client.post("/api/access/changes", json={"changes": [
        {"group_id": b["group"], "network_id": a["network"], "action": "allow"}]})
    assert r.status_code == 400
    r = client.post("/api/routers", json={"peer_id": a["site"], "vendor": "mikrotik", "host": "h", "username": "u",
                                          "secret": "pw"})
    assert r.status_code == 404
    # subnet conflicts never name another organization's network
    r = client.post("/api/networks", json={"name": "dup", "subnet": "10.21.0.0/24"})
    assert r.status_code == 409 and "LAN-21" not in r.json()["detail"]


def test_superadmin_header_switching(client, db, populated):
    _login(client, populated["root"])
    a, b = populated["objs_a"], populated["objs_b"]
    all_ids = _ids(client.get("/api/peers").json())
    assert {a["peer"], b["peer"]} <= all_ids
    rows = client.get("/api/peers").json()
    assert {r["org_id"] for r in rows if r["id"] in (a["peer"], b["peer"])} == {populated["org_a"], populated["org_b"]}
    client.headers[ORG_HEADER] = str(populated["org_b"])
    only_b = _ids(client.get("/api/peers").json())
    assert b["peer"] in only_b and a["peer"] not in only_b
    assert client.get(f"/api/peers/{a['peer']}").status_code == 404
    r = client.post("/api/networks", json={"name": "B-extra", "subnet": "10.99.0.0/24"})
    assert r.status_code == 201 and db.get(Network, r.json()["id"]).org_id == populated["org_b"]
    # creating a user for an organization: active one wins
    r = client.post("/api/v1/users", json={"username": "newb", "password": "secret123", "password_confirm": "secret123"})
    assert r.status_code == 201 and r.json()["org_id"] == populated["org_b"]
    client.headers[ORG_HEADER] = "999"
    assert client.get("/api/peers").status_code == 404
    client.headers.pop(ORG_HEADER)
    # without a header creates go to Default unless the request names an organization
    r = client.post("/api/v1/users", json={"username": "newa", "password": "secret123", "password_confirm": "secret123",
                                           "org_id": populated["org_a"]})
    assert r.status_code == 201 and r.json()["org_id"] == populated["org_a"] and r.json()["org_name"] == "Acme"
    r = client.post("/api/networks", json={"name": "D-extra", "subnet": "10.98.0.0/24"})
    assert db.get(Network, r.json()["id"]).org_id == DEFAULT_ORG_ID


def test_header_is_ignored_for_non_superadmins(client, db, populated):
    _login(client, populated["a"])
    client.headers[ORG_HEADER] = str(populated["org_b"])
    ids = _ids(client.get("/api/peers").json())
    assert populated["objs_a"]["peer"] in ids and populated["objs_b"]["peer"] not in ids
    r = client.post("/api/networks", json={"name": "A-extra", "subnet": "10.97.0.0/24"})
    assert db.get(Network, r.json()["id"]).org_id == populated["org_a"]
    # org admins cannot pick an organization or grant superadmin
    r = client.post("/api/v1/users", json={"username": "sneaky", "password": "secret123",
                                           "password_confirm": "secret123", "org_id": populated["org_b"]})
    assert r.status_code == 403
    r = client.patch(f"/api/v1/users/{populated['objs_a']['user']}", json={"is_superadmin": True})
    assert r.status_code == 403


def test_org_admin_cannot_touch_a_superadmin_of_its_org(client, db, world):
    local = _user(db, "local-admin", DEFAULT_ORG_ID, superadmin=False)
    _login(client, local)
    r = client.post(f"/api/v1/users/{world['root'].id}/reset-password", json={"new_password": "x" * 10})
    assert r.status_code == 403
    assert client.get("/api/system/server-config").status_code == 403


def test_audit_and_logs_are_scoped(client, db, populated):
    _login(client, populated["b"])
    entries = client.get("/api/audit").json()
    assert entries and all(e.get("target_id") not in (populated["objs_a"]["peer"],) or e["target_type"] != "peer"
                           for e in entries)
    from app.models.audit import AuditLog
    assert {a.org_id for a in db.query(AuditLog).filter(AuditLog.target_type == "peer",
                                                         AuditLog.target_id == populated["objs_a"]["peer"])} \
        == {populated["org_a"]}


# ── Enrollment ─────────────────────────────────────────────────────────────────

def test_enrollment_key_creates_peer_in_its_org(client, db, world):
    _login(client, world["b"])
    group = client.post("/api/groups", json={"name": "Servers"}).json()
    created = client.post("/api/enrollment-keys", json={"name": "srv", "group_ids": [group["id"]]}).json()
    assert db.get(EnrollmentKey, created["id"]).org_id == world["org_b"]
    r = client.post("/api/v1/client/enroll", json={"key": created["key"], "hostname": "web-01", "os": "linux"})
    assert r.status_code == 201, r.text
    peer = db.get(Peer, r.json()["device_id"])
    machine = db.query(User).filter(User.username == "web-01").one()
    assert peer.org_id == world["org_b"] and machine.org_id == world["org_b"]
    assert {ug.group_id for ug in db.query(UserGroup).filter(UserGroup.user_id == machine.id)} == {group["id"]}
    # A's admin cannot use B's groups in a key
    _login(client, world["a"])
    assert client.post("/api/enrollment-keys", json={"name": "x", "group_ids": [group["id"]]}).status_code == 422


# ── Network-level isolation ────────────────────────────────────────────────────

def _peer(db, name, ip, key, org_id, **kw):
    p = Peer(name=name, peer_type="roadwarrior", private_key="k", public_key=key, assigned_ip=ip, org_id=org_id, **kw)
    db.add(p)
    db.commit()
    return p


def test_firewall_compile_never_crosses_orgs(db):
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn", firewall_enabled=True))
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    a_peer = _peer(db, "a1", "100.169.0.11/32", "ka", 1)
    b_peer = _peer(db, "b1", "100.169.0.21/32", "kb", 2)
    b_peer2 = _peer(db, "b2", "100.169.0.22/32", "kb2", 2)
    lan_a = Network(name="lan-a", subnet="10.1.0.0/24", org_id=1)
    lan_b = Network(name="lan-b", subnet="10.2.0.0/24", org_id=2)
    db.add_all([lan_a, lan_b])
    ga = PeerGroup(name="All", org_id=1)
    gb = PeerGroup(name="All", org_id=2)
    db.add_all([ga, gb])
    db.flush()
    db.add_all([
        PeerGroupMember(peer_id=a_peer.id, group_id=ga.id),
        PeerGroupMember(peer_id=b_peer.id, group_id=gb.id),
        # a stray cross-org membership and grant must never open anything
        PeerGroupMember(peer_id=b_peer.id, group_id=ga.id),
        GroupNetworkAccess(group_id=ga.id, network_id=lan_a.id, action="allow"),
        GroupNetworkAccess(group_id=gb.id, network_id=lan_b.id, action="allow"),
        GroupNetworkAccess(group_id=gb.id, network_id=lan_a.id, action="allow"),
    ])
    # B's resource names the whole shared tunnel subnet: A's device must be carved out of it.
    res = IpGroup(name="tunnel", network_id=lan_b.id, org_id=2)
    db.add(res)
    db.flush()
    db.add(IpGroupEntry(ip_group_id=res.id, ip_address="100.169.0.0/16"))
    db.add(Policy(source_group_id=gb.id, dest_ip_group_id=res.id, direction="outbound", action="allow", org_id=2))
    db.commit()

    b_rules = compile_access(db, b_peer.id)
    import ipaddress
    reach = [ipaddress.ip_network(c) for c in b_rules.full]
    assert any(ipaddress.ip_address("10.2.0.5") in n for n in reach)
    assert not any(ipaddress.ip_address("10.1.0.5") in n for n in reach)
    assert not any(ipaddress.ip_address("100.169.0.11") in n for n in reach)
    assert any(ipaddress.ip_address("100.169.0.22") in n for n in reach)  # same org stays reachable
    a_rules = compile_access(db, a_peer.id)
    assert "10.1.0.0/24" in a_rules.full and "10.2.0.0/24" not in a_rules.full

    from app.services.iptables_service import build_rules
    payload, _ = build_rules(db, "eth0", "203.0.113.1")
    forward = [line for line in payload.splitlines() if "NETLOOM-FWD" in line and "ACCEPT" in line]
    assert not any("-s 100.169.0.21/32 -d 10.1.0.0/24" in line for line in forward)
    assert not any("-s 100.169.0.21/32 -d 100.169.0.11/32" in line for line in forward)
    assert any("-s 100.169.0.21/32 -d 10.2.0.0/24" in line for line in forward)


def test_mesh_never_pairs_across_orgs(db):
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn", firewall_enabled=False, mesh_enabled=True))
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    a = _peer(db, "ana", "100.169.0.11/32", "ka", 1)
    a2 = _peer(db, "alba", "100.169.0.13/32", "ka2", 1)
    b = _peer(db, "beto", "100.169.0.12/32", "kb", 2)
    for p, port in ((a, 51821), (a2, 51823), (b, 51822)):
        mesh_service.report_candidates(db, p, listen_port=port, local_endpoints=[f"192.168.1.{p.id}:{port}"], now=NOW)
    assert [p.name for p in mesh_service.peers_for(db, a, {}, now=NOW)] == ["alba"]
    assert mesh_service.peers_for(db, b, {}, now=NOW) == []


def test_dns_publishes_only_default_org_names(db):
    from app.services import dns_service
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn", dns_enabled=True))
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    _peer(db, "Ana", "100.169.0.11/32", "ka", 1)
    _peer(db, "Beto", "100.169.0.12/32", "kb", 2)
    zone = dns_service.build_zone(db)
    assert "ana.netloom" in zone.names and "beto.netloom" not in zone.names


def test_client_routes_only_include_own_org_lans(db):
    from app.services.policy_compiler import compile_client_allowed_ips
    db.add(ServerConfig(private_key="s", public_key="spub", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    db.add(Organization(id=2, name="Otra", slug="otra"))
    db.commit()
    b = _peer(db, "beto", "100.169.0.12/32", "kb", 2)
    db.add_all([Network(name="lan-a", subnet="10.1.0.0/24", org_id=1), Network(name="lan-b", subnet="10.2.0.0/24", org_id=2)])
    db.commit()
    routes = compile_client_allowed_ips(db, b.id)
    assert "10.2.0.0/24" in routes and "10.1.0.0/24" not in routes


# ── Migration backfill ────────────────────────────────────────────────────────

def test_migration_backfills_default_org(tmp_path, monkeypatch):
    from tests.test_migrations import BACKEND, IS_POSTGRES, _fresh_postgres_url  # noqa: F401
    from alembic import command
    from alembic.config import Config
    from app.config import settings
    from app.database import make_engine

    if IS_POSTGRES:
        url = _fresh_postgres_url()
        monkeypatch.setattr(settings, "database_url_override", url)
    else:
        db_file = tmp_path / "old.db"
        monkeypatch.setattr(settings, "db_path", str(db_file))
        url = f"sqlite:///{db_file}"
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "c7d8e9f0a1b2")
    eng = make_engine(url)
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO users (username, password_hash, is_active, is_admin, must_change_password, "
                          "onboarding_completed, failed_login_count, auth_source, role, totp_enabled) VALUES "
                          "('admin', 'x', :t, :t, :f, :t, 0, 'local', 'admin', :f), "
                          "('juan', 'x', :t, :f, :f, :t, 0, 'local', 'admin', :f)"), {"t": True, "f": False})
        conn.execute(text("INSERT INTO networks (name, subnet, network_type, is_default, nat_enabled) "
                          "VALUES ('LAN', '10.5.0.0/24', 'lan', :t, :t)"), {"t": True})
        conn.execute(text("INSERT INTO audit_log (action) VALUES ('x')"))
    eng.dispose()

    command.upgrade(cfg, "head")
    eng = make_engine(url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT id, slug FROM organizations")).all() == [(1, "default")]
        users = dict(conn.execute(text("SELECT username, is_superadmin FROM users")).all())
        assert bool(users["admin"]) is True and bool(users["juan"]) is False
        for table in ("users", "networks", "audit_log", "peer_groups"):
            assert set(conn.execute(text(f"SELECT DISTINCT org_id FROM {table}")).scalars()) <= {1}
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar() == 2
    # two organizations may now have a group with the same name
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO organizations (name, slug) VALUES ('Otra', 'otra')"))
        conn.execute(text("INSERT INTO peer_groups (name, is_active, org_id) VALUES ('Dup', :t, 1), ('Dup', :t, 2)"),
                     {"t": True})
        conn.execute(text("DELETE FROM peer_groups WHERE name = 'Dup'"))
        conn.execute(text("DELETE FROM organizations WHERE slug = 'otra'"))
    eng.dispose()

    command.downgrade(cfg, "c7d8e9f0a1b2")
    eng = make_engine(url)
    with eng.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM networks")).scalar() == 1
    eng.dispose()
