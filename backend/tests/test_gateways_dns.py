"""Internal DNS and gateways: zone, DNS wire format, device configs, internet exit routing, API."""
import json
import socket
import struct
import sys
import threading
from pathlib import Path

import pytest

from app import dns
from app.models.dns_record import DnsRecord
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import dns_service, exit_service
from app.services.auth_service import create_access_token, hash_password
from app.services.dns_service import Zone

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
import netloom_mesh_agent as agent  # noqa: E402


def query(name: str, qtype: int = dns.A, qid: int = 0x1234) -> bytes:
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + q + struct.pack("!HH", qtype, 1)


def rcode(reply: bytes) -> int:
    return struct.unpack("!H", reply[2:4])[0] & 0xF


def answers(reply: bytes) -> int:
    return struct.unpack("!H", reply[6:8])[0]


ZONE = Zone("netloom", {"lucia-laptop.netloom": ["100.169.0.12"], "nas.netloom": ["10.0.0.5", "fd00::5"]})


def test_answers_a_device_name_with_its_address():
    reply = dns.answer(query("Lucia-Laptop.netloom"), ZONE)
    assert rcode(reply) == 0 and answers(reply) == 1
    assert reply[:2] == b"\x12\x34" and reply.endswith(socket.inet_aton("100.169.0.12"))
    assert struct.unpack("!H", reply[2:4])[0] & 0x0400  # authoritative


def test_aaaa_and_a_are_kept_apart():
    assert answers(dns.answer(query("nas.netloom", dns.AAAA), ZONE)) == 1
    assert answers(dns.answer(query("nas.netloom", dns.A), ZONE)) == 1
    no_v6 = dns.answer(query("lucia-laptop.netloom", dns.AAAA), ZONE)
    assert rcode(no_v6) == 0 and answers(no_v6) == 0  # NODATA, not NXDOMAIN


def test_unknown_names_in_the_domain_are_nxdomain_and_others_are_forwarded():
    assert rcode(dns.answer(query("nadie.netloom"), ZONE)) == 3
    assert dns.answer(query("example.com"), ZONE) is None
    assert dns.answer(query("netloom.example.com"), ZONE) is None


@pytest.mark.parametrize("msg", [b"", b"\x00" * 11, query("a.netloom")[:-3], b"\x12\x34\x81\x00" + query("a.netloom")[4:]])
def test_malformed_or_response_packets_are_not_answered(msg):
    assert dns.answer(msg, ZONE) is None


def test_server_answers_locally_and_forwards_the_rest_over_udp():
    upstream = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    upstream.bind(("127.0.0.1", 0))
    up_port = upstream.getsockname()[1]

    def fake_upstream():
        msg, addr = upstream.recvfrom(4096)
        upstream.sendto(msg[:2] + b"\x81\x80" + msg[4:], addr)  # echo as an empty answer

    threading.Thread(target=fake_upstream, daemon=True).start()
    server = dns.DnsServer("127.0.0.1", lambda: ZONE, lambda: ["127.0.0.1"], port=0)
    real_forward = dns.forward
    server_forward = lambda msg, ups, timeout=2.0: _forward_to(msg, up_port)  # noqa: E731
    dns.forward = server_forward
    try:
        server.start()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
            c.settimeout(3)
            c.sendto(query("lucia-laptop.netloom"), ("127.0.0.1", server.port))
            assert answers(c.recvfrom(4096)[0]) == 1
            c.sendto(query("example.com", qid=7), ("127.0.0.1", server.port))
            reply = c.recvfrom(4096)[0]
            assert reply[:2] == b"\x00\x07" and struct.unpack("!H", reply[2:4])[0] & 0x8000
    finally:
        dns.forward = real_forward
        upstream.close()


def _forward_to(msg: bytes, port: int) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(2)
        s.sendto(msg, ("127.0.0.1", port))
        return s.recvfrom(4096)[0]


def test_unreachable_upstreams_give_servfail():
    reply = dns.forward(query("example.com"), ["127.0.0.1"], timeout=0.2)
    assert rcode(reply) == 2


def test_system_upstreams_read_resolv_conf(tmp_path):
    f = tmp_path / "resolv.conf"
    f.write_text("search lan\nnameserver 192.168.1.1\nnameserver fd00::1\n")
    assert dns.system_upstreams(str(f)) == ["192.168.1.1", "fd00::1"]


@pytest.mark.parametrize("name,want", [("Lucía Laptop", "lucia-laptop"), ("NAS__01", "nas-01"), ("!!!", "device")])
def test_device_names_become_dns_labels(name, want):
    assert dns_service.slug(name) == want


# ── Zone and configs from the database ─────────────────────────────────────────

def _cfg(db, **kw):
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn",
                       **kw)
    db.add(cfg)
    db.commit()
    return cfg


def _peer(db, name, ip, **kw):
    p = Peer(name=name, public_key=f"pub-{name}", private_key="priv", assigned_ip=ip, peer_type=kw.pop("peer_type", "roadwarrior"), **kw)
    db.add(p)
    db.commit()
    return p


def test_zone_has_hub_devices_and_custom_records_first_device_wins(db):
    _cfg(db, vpn_domain="corp.vpn")
    _peer(db, "Lucía", "100.169.0.12/32")
    _peer(db, "lucia", "100.169.0.13/32")
    _peer(db, "apagado", "100.169.0.14/32", is_enabled=False)
    db.add(DnsRecord(name="nas", address="10.0.0.5"))
    db.commit()
    zone = dns_service.build_zone(db)
    assert zone.domain == "corp.vpn"
    assert zone.names["hub.corp.vpn"] == ["100.169.0.1"]
    assert zone.names["lucia.corp.vpn"] == ["100.169.0.12"]
    assert "apagado.corp.vpn" not in zone.names
    assert zone.names["nas.corp.vpn"] == ["10.0.0.5"]


def test_devices_get_the_hub_as_dns_with_the_search_domain(db):
    from app.services.config_service import generate_client_config

    cfg = _cfg(db, dns="1.1.1.1")
    p = _peer(db, "lucia", "100.169.0.12/32")
    assert "DNS = 1.1.1.1" in generate_client_config(p, cfg, ["100.169.0.0/16"])
    cfg.dns_enabled = True
    assert "DNS = 100.169.0.1, netloom" in generate_client_config(p, cfg, ["100.169.0.0/16"])
    p.dns = "9.9.9.9"
    assert "DNS = 9.9.9.9" in generate_client_config(p, cfg, ["100.169.0.0/16"])


# ── Internet exit ──────────────────────────────────────────────────────────────

def test_exit_plan_cleans_up_then_routes_wg0_ingress_through_the_exit_peer(db):
    _cfg(db)
    site = _peer(db, "planta", "100.169.0.30/32", peer_type="branch_office", remote_subnets=json.dumps(["10.10.0.0/24"]))
    cmds = exit_service.plan(site, "wg0")
    assert cmds[:4] == [["ip", "rule", "del", "priority", p] for p in exit_service.PRIORITIES] + [["ip", "route", "flush", "table", "51900"]]
    assert ["wg", "set", "wg0", "peer", "pub-planta", "allowed-ips", "100.169.0.30/32,10.10.0.0/24,0.0.0.0/0"] in cmds
    assert ["ip", "rule", "add", "priority", "30980", "iif", "wg0", "from", "100.169.0.30", "lookup", "main"] in cmds
    assert cmds[-1] == ["ip", "rule", "add", "priority", "31000", "iif", "wg0", "lookup", "51900"]
    assert exit_service.plan(None, "wg0") == cmds[:4]


def test_disabled_exit_peer_is_ignored(db):
    cfg = _cfg(db)
    p = _peer(db, "planta", "100.169.0.30/32", is_enabled=False)
    cfg.exit_peer_id = p.id
    db.commit()
    assert exit_service.exit_peer(db) is None


def test_becoming_the_exit_bumps_that_device_revision(db):
    from app.services.sync_service import refresh_revisions

    cfg = _cfg(db)
    p = _peer(db, "planta", "100.169.0.30/32")
    refresh_revisions(db)
    before = p.desired_config_hash
    cfg.exit_peer_id = p.id
    db.commit()
    assert p.id in refresh_revisions(db)
    assert p.desired_config_hash != before


# ── API ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def admin(client, db, monkeypatch):
    from app.services import wg_service
    monkeypatch.setattr(wg_service, "apply_config", lambda *a, **k: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    _cfg(db)
    user = User(username="root", password_hash=hash_password("secret123"), is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return user


def test_dns_settings_round_trip_and_validation(client, admin):
    assert client.get("/api/dns").json() == {"enabled": False, "domain": "netloom", "upstream": None, "hub_ip": "100.169.0.1"}
    r = client.put("/api/dns", json={"enabled": True, "domain": "Corp.VPN.", "upstream": "1.1.1.1, 9.9.9.9"})
    assert r.status_code == 200, r.text
    assert r.json()["domain"] == "corp.vpn" and r.json()["enabled"] is True
    assert client.put("/api/dns", json={"upstream": "dns.google"}).status_code == 422
    assert client.put("/api/dns", json={"domain": "mal dominio"}).status_code == 422


def test_records_crud_and_clash_with_a_device(client, admin, db):
    _peer(db, "lucia", "100.169.0.12/32")
    r = client.post("/api/dns/records", json={"name": "NAS", "address": "10.0.0.5"})
    assert r.status_code == 201, r.text
    assert r.json()["fqdn"] == "nas.netloom"
    assert client.post("/api/dns/records", json={"name": "lucia", "address": "10.0.0.6"}).status_code == 409
    assert client.post("/api/dns/records", json={"name": "x", "address": "no-ip"}).status_code == 422
    listed = {(x["name"], x["source"]) for x in client.get("/api/dns/records").json()}
    assert {("hub", "hub"), ("lucia", "device"), ("nas", "custom")} <= listed
    assert client.delete(f"/api/dns/records/{r.json()['id']}").status_code == 204
    assert ("nas", "custom") not in {(x["name"], x["source"]) for x in client.get("/api/dns/records").json()}


def test_gateways_lists_sites_and_sets_the_exit(client, admin, db):
    site = _peer(db, "planta", "100.169.0.30/32", peer_type="branch_office", remote_subnets=json.dumps(["10.10.0.0/24"]))
    off = _peer(db, "apagado", "100.169.0.31/32", is_enabled=False)
    body = client.get("/api/gateways").json()
    assert body["sites"][0]["subnets"] == ["10.10.0.0/24"]
    assert {c["peer_id"] for c in body["exit_candidates"]} == {site.id}
    assert client.put("/api/gateways/exit", json={"peer_id": off.id}).status_code == 409
    r = client.put("/api/gateways/exit", json={"peer_id": site.id})
    assert r.status_code == 200 and r.json()["exit_peer_id"] == site.id
    assert client.put("/api/gateways/exit", json={"peer_id": None}).json()["exit_peer_id"] is None


def test_gateways_need_an_admin(client, db):
    _cfg(db)
    assert client.get("/api/gateways").status_code == 401


# ── Agent side ─────────────────────────────────────────────────────────────────

def test_agent_exit_node_masquerades_tunnel_traffic(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "sh", lambda *a, **k: calls.append((a, k.get("input"))) or "")
    node = agent.ExitNode()
    node.set(True)
    assert (("sysctl", "-qw", "net.ipv4.ip_forward=1"), None) in calls
    script = next(i for a, i in calls if a[:2] == ("nft", "-f"))
    assert f'iifname "{agent.IFACE}" oifname != "{agent.IFACE}" masquerade' in script
    calls.clear()
    node.set(True)
    assert calls == []
    node.set(False)
    assert calls == [(("nft", "delete", "table", "ip", agent.EXIT_TABLE), None)]


def test_agent_sets_split_dns_only_for_the_vpn_domain(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "sh", lambda *a, **k: calls.append(a) or "")
    monkeypatch.setattr(agent.shutil, "which", lambda _n: "/usr/bin/resolvectl")
    agent.set_dns({"metadata": {"dns_domain": "netloom"}, "interface": {"dns": "100.169.0.1, netloom"}})
    assert calls == [("resolvectl", "dns", agent.IFACE, "100.169.0.1"), ("resolvectl", "domain", agent.IFACE, "~netloom")]
    calls.clear()
    agent.set_dns({"metadata": {}, "interface": {"dns": "1.1.1.1"}})
    assert calls == []
