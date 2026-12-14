"""Extra overlays (wg1, ...) get the hub DNS, the TLS relay and the wg_down alert like wg0.

Every wg0 output (zone, client config, relay target, alert key) must stay exactly as before.
"""
import asyncio
import socket
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import dns, nat
from app.models.alert import Alert
from app.models.dns_record import DnsRecord
from app.models.organization import DEFAULT_ORG_ID, Organization
from app.models.overlay import Overlay
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import alert_service, dns_service, exit_service, overlay_service, wg_service
from app.services.alert_service import SystemState, evaluate
from app.services.auth_service import create_access_token, hash_password
from app.services.config_service import generate_client_config
from app.services.policy_compiler import compile_client_allowed_ips
from app.services.tenancy import ORG_HEADER
from tests.conftest import TestingSessionLocal

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
import netloom_mesh_agent as agent  # noqa: E402


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def hub(db, monkeypatch):
    monkeypatch.setattr(wg_service, "apply_config", lambda db: None)
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda *a, **k: {})
    monkeypatch.setattr(overlay_service, "interface_up", lambda iface: False)
    cfg = ServerConfig(private_key="srv-priv", public_key="srv-pub", listen_port=51820, address="100.169.0.1/16",
                       endpoint="vpn.example.com", dns="1.1.1.1")
    db.add(cfg)
    db.commit()
    return cfg


@pytest.fixture
def admin(client, db, hub):
    u = User(username="root", password_hash=hash_password("secret123"), is_admin=True, is_superadmin=True,
             must_change_password=False, role="admin")
    db.add(u)
    db.commit()
    client.cookies.set("netloom_token", create_access_token(u.id))
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    return u


def _overlay(client, **body):
    r = client.post("/api/overlays", json={"name": "Clientes", "subnet": "10.60.0.0/24", **body})
    assert r.status_code == 201, r.text
    return r.json()


def _device(client, name, **body):
    r = client.post("/api/peers/roadwarrior", json={"name": name, **body})
    assert r.status_code == 201, r.text
    return r.json()


def _query(name: str, qtype: int = dns.A) -> bytes:
    q = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    return struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0) + q + struct.pack("!HH", qtype, 1)


def _rcode(reply: bytes) -> int:
    return reply[3] & 0x0F


def _addresses(reply: bytes) -> list[str]:
    """A records of a reply built by dns.answer (fixed-size answers after the question)."""
    i = 12
    while reply[i]:
        i += 1 + reply[i]
    end = i + 5
    out, i = [], end
    while i + 12 <= len(reply):
        _ptr, kind, _cls, _ttl, size = struct.unpack("!HHHIH", reply[i:i + 12])
        out.append(socket.inet_ntop(socket.AF_INET if kind == dns.A else socket.AF_INET6, reply[i + 12:i + 12 + size]))
        i += 12 + size
    return out


# ── 1. Internal DNS per overlay ───────────────────────────────────────────────

def test_overlay_zone_has_only_its_peers_and_wg0_zone_is_unchanged(client, db, admin, hub):
    prod = _device(client, "prod")
    before = dns_service.build_zone(db)
    ov = _overlay(client)
    cli = _device(client, "cli", overlay_id=ov["id"])
    _overlay(client, name="Lab", subnet="10.61.0.0/24")
    lab = _device(client, "lab-pc", overlay_id=2)
    db.add(DnsRecord(name="nas", address="100.169.0.50", org_id=DEFAULT_ORG_ID))
    db.commit()

    zone = dns_service.build_overlay_zone(db, ov["id"])
    assert zone.domain == "netloom"
    assert zone.names["hub.netloom"] == ["10.60.0.1"]
    assert zone.names["cli.netloom"] == [cli["assigned_ip"].split("/")[0]]
    assert "prod.netloom" not in zone.names and "lab-pc.netloom" not in zone.names
    assert zone.names["nas.netloom"] == ["100.169.0.50"]  # the overlay's organization (Default) records

    # wg0: same names as before the overlays existed, plus the new Default record only.
    after = dns_service.build_zone(db)
    assert {k: v for k, v in after.names.items() if k != "nas.netloom"} == before.names
    assert after.names["hub.netloom"] == ["100.169.0.1"]
    assert f"{dns_service.slug(prod['name'])}.netloom" in after.names
    assert "cli.netloom" not in after.names and "lab-pc.netloom" not in after.names
    assert lab["overlay_id"] == 2

    # Answers per listener: the same name resolves on its own listener only.
    assert _addresses(dns.answer(_query("cli.netloom"), zone)) == ["10.60.0.2"]
    assert _rcode(dns.answer(_query("prod.netloom"), zone)) == 3
    assert _rcode(dns.answer(_query("cli.netloom"), after)) == 3
    assert dns.answer(_query("example.com"), zone) is None  # forwarded, as on wg0


def test_overlay_zone_never_shows_other_organizations(client, db, admin, hub):
    acme = Organization(name="Acme", slug="acme")
    db.add(acme)
    db.commit()
    ov = _overlay(client, org_id=acme.id)
    client.headers[ORG_HEADER] = str(acme.id)
    mine = _device(client, "acme-pc", overlay_id=ov["id"])
    client.headers.pop(ORG_HEADER)
    _device(client, "prod")
    db.add_all([DnsRecord(name="default-nas", address="100.169.0.50", org_id=DEFAULT_ORG_ID),
                DnsRecord(name="acme-nas", address="10.60.0.200", org_id=acme.id)])
    # A stray row of another organization in the overlay (should never exist) is still not published.
    db.add(Peer(name="intruder", peer_type="roadwarrior", private_key="k", public_key="intruder=",
                assigned_ip="10.60.0.99/32", overlay_id=ov["id"], org_id=DEFAULT_ORG_ID))
    db.commit()

    zone = dns_service.build_overlay_zone(db, ov["id"])
    assert set(zone.names) == {"hub.netloom", "acme-pc.netloom", "acme-nas.netloom"}
    assert zone.names["acme-pc.netloom"] == [mine["assigned_ip"].split("/")[0]]
    wg0 = dns_service.build_zone(db)
    assert "acme-pc.netloom" not in wg0.names and "acme-nas.netloom" not in wg0.names
    assert "intruder.netloom" not in wg0.names


def test_dns_records_api_for_an_organization_with_an_overlay(client, db, admin, hub):
    acme, other = Organization(name="Acme", slug="acme"), Organization(name="Other", slug="other")
    db.add_all([acme, other])
    db.commit()
    ov = _overlay(client, org_id=acme.id)
    client.headers[ORG_HEADER] = str(acme.id)
    _device(client, "acme-pc", overlay_id=ov["id"])
    r = client.post("/api/dns/records", json={"name": "printer", "address": "10.60.0.250"})
    assert r.status_code == 201, r.text
    assert db.get(DnsRecord, r.json()["id"]).org_id == acme.id
    assert client.post("/api/dns/records", json={"name": "acme-pc", "address": "10.60.0.9"}).status_code == 409
    listed = {(x["name"], x["address"], x["source"]) for x in client.get("/api/dns/records").json()}
    assert ("printer", "10.60.0.250", "custom") in listed and ("hub", "10.60.0.1", "hub") in listed
    assert ("acme-pc", "10.60.0.2", "device") in listed
    assert dns_service.build_overlay_zone(db, ov["id"]).names["printer.netloom"] == ["10.60.0.250"]
    assert "printer.netloom" not in dns_service.build_zone(db).names

    # An organization without overlays still has nowhere to publish names.
    client.headers[ORG_HEADER] = str(other.id)
    assert client.get("/api/dns/records").json() == []
    assert client.post("/api/dns/records", json={"name": "x", "address": "10.0.0.1"}).status_code == 409

    # Default (no header) lists exactly the wg0 zone, as before.
    client.headers.pop(ORG_HEADER)
    listed = {(x["name"], x["address"]) for x in client.get("/api/dns/records").json()}
    assert listed == {(fqdn[:-len(".netloom")], a) for fqdn, addrs in dns_service.build_zone(db).names.items()
                      for a in addrs}


def test_overlay_clients_get_the_overlay_hub_as_dns_and_wg0_configs_are_byte_identical(client, db, admin, hub):
    legacy = db.get(Peer, _device(client, "prod")["id"])
    hub.dns_enabled = True
    db.commit()

    def wg0_conf():
        db.refresh(legacy)
        return generate_client_config(legacy, hub, compile_client_allowed_ips(db, legacy.id))

    before = wg0_conf()
    assert "DNS = 100.169.0.1, netloom" in before
    ov = _overlay(client)
    member = _device(client, "cli", overlay_id=ov["id"])
    assert wg0_conf() == before
    assert client.get(f"/api/peers/{legacy.id}/config").text == client.get(f"/api/peers/{legacy.id}/config").text

    conf = client.get(f"/api/peers/{member['id']}/config").text
    assert "DNS = 10.60.0.1, netloom" in conf
    view = overlay_service.server_view(db, db.get(Peer, member["id"]))
    assert dns_service.domain_of(view) == "netloom" and view.dns_enabled is True

    # An explicit DNS on the overlay is the admin's choice and wins.
    client.patch(f"/api/overlays/{ov['id']}", json={"dns": "9.9.9.9"})
    assert "DNS = 9.9.9.9" in client.get(f"/api/peers/{member['id']}/config").text
    # Internal DNS off: the overlay falls back to its own / the server DNS, as before.
    client.patch(f"/api/overlays/{ov['id']}", json={"dns": ""})
    hub.dns_enabled = False
    db.commit()
    assert "DNS = 1.1.1.1" in client.get(f"/api/peers/{member['id']}/config").text
    assert wg0_conf() == before.replace("DNS = 100.169.0.1, netloom", "DNS = 1.1.1.1")


@pytest.fixture
def listeners(db, monkeypatch):
    """Run app.dns for real on loopback addresses with ephemeral ports."""
    import app.database

    monkeypatch.setattr(app.database, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(dns, "AUTOSTART", True)
    monkeypatch.setattr(dns, "PORT", 0)
    monkeypatch.setattr(dns, "_running", None)
    monkeypatch.setattr(dns, "_overlays", {})
    monkeypatch.setattr(dns, "system_upstreams", lambda *a: ["127.0.0.1"])
    cfg = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="127.0.0.1/8",
                       endpoint="vpn", dns_enabled=True, dns_upstream="127.0.0.1")
    db.add(cfg)
    db.commit()
    yield cfg
    for server in [dns._running, *dns._overlays.values()]:
        if server is not None:
            server.stop()


def _ask(server, name):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
        c.settimeout(3)
        c.sendto(_query(name), (server.bind_ip, server.port))
        return c.recvfrom(4096)[0]


def _add_overlay(db, oid, address, enabled=True, org_id=DEFAULT_ORG_ID):
    ov = Overlay(id=oid, name=f"ov{oid}", interface_name=f"wg{oid}", subnet=str(__import__("ipaddress").ip_interface(address).network),
                 address=address, listen_port=51820 + oid, private_key="k", public_key=f"p{oid}", enabled=enabled,
                 org_id=org_id)
    db.add(ov)
    db.commit()
    return ov


def test_one_listener_per_enabled_overlay_answering_its_own_zone(db, listeners):
    _add_overlay(db, 1, "127.0.1.1/24")
    _add_overlay(db, 2, "127.0.2.1/24", enabled=False)
    db.add_all([
        Peer(name="prod", peer_type="roadwarrior", private_key="k", public_key="a=", assigned_ip="127.0.0.5/32"),
        Peer(name="cli", peer_type="roadwarrior", private_key="k", public_key="b=", assigned_ip="127.0.1.5/32",
             overlay_id=1),
    ])
    db.commit()

    dns.start_from_db()
    wg0 = dns._running
    assert wg0 is not None and wg0.bind_ip == "127.0.0.1"
    assert set(dns._overlays) == {1} and dns._overlays[1].bind_ip == "127.0.1.1"
    assert dns.wanted_overlay_listeners(db) == {1: "127.0.1.1"}

    assert _addresses(_ask(wg0, "prod.netloom")) == ["127.0.0.5"]
    assert _rcode(_ask(wg0, "cli.netloom")) == 3
    assert _addresses(_ask(wg0, "hub.netloom")) == ["127.0.0.1"]
    ov = dns._overlays[1]
    assert _addresses(_ask(ov, "cli.netloom")) == ["127.0.1.5"]
    assert _rcode(_ask(ov, "prod.netloom")) == 3
    assert _addresses(_ask(ov, "hub.netloom")) == ["127.0.1.1"]
    # Our own listener addresses are never used as upstreams (no forwarding loops).
    assert dns._upstreams() == ["1.1.1.1"]

    # Idempotent; enabling wg2 adds its listener, disabling wg1 removes it.
    dns.start_from_db()
    assert dns._running is wg0 and dns._overlays[1] is ov
    db.get(Overlay, 2).enabled = True
    db.get(Overlay, 1).enabled = False
    db.commit()
    dns.start_from_db()
    assert set(dns._overlays) == {2}
    assert not ov.running

    # Deleting an overlay or turning DNS off drops overlay listeners; wg0 behaves as it always did.
    db.delete(db.get(Overlay, 2))
    db.commit()
    dns.start_from_db()
    assert dns._overlays == {}
    db.get(Overlay, 1).enabled = True
    db.commit()
    dns.start_from_db()
    assert set(dns._overlays) == {1}
    listeners.dns_enabled = False
    db.commit()
    dns.start_from_db()
    assert dns._overlays == {} and dns._running is wg0


def test_stop_releases_the_listener_thread(db):
    server = dns.DnsServer("127.0.0.1", lambda: dns_service.Zone("netloom", {}), lambda: [], port=0).start()
    server.stop()
    server.thread.join(timeout=3)
    assert not server.thread.is_alive()


def test_overlay_api_changes_resync_the_dns_listeners(client, db, admin, hub, monkeypatch):
    calls = []
    monkeypatch.setattr(dns, "start_from_db", lambda: calls.append(True))
    ov = _overlay(client)
    client.post(f"/api/overlays/{ov['id']}/disable")
    client.post(f"/api/overlays/{ov['id']}/enable")
    client.delete(f"/api/overlays/{ov['id']}")
    client.put("/api/dns", json={"enabled": False})
    assert len(calls) == 5


# ── 2. TLS relay and STUN ─────────────────────────────────────────────────────

@pytest.mark.parametrize("line,want", [
    (b"NLRELAY1 tok\n", ("tok", None)),
    (b"NLRELAY1 tok 42\n", ("tok", 42)),
    (b"NLRELAY1 tok x\n", None),
    (b"NLRELAY1 tok 1 2\n", None),
    (b"NLRELAY1 \n", None),
    (b"HELLO tok\n", None),
])
def test_relay_hello(line, want):
    assert nat.parse_hello(line) == want


def _relay_world(db):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    alice = User(username="alice", password_hash="x")
    bob = User(username="bob", password_hash="x")
    db.add_all([alice, bob])
    db.commit()
    on = _add_overlay(db, 1, "10.60.0.1/24")
    off = _add_overlay(db, 2, "10.61.0.1/24", enabled=False)
    peers = dict(
        wg0=Peer(name="a0", peer_type="roadwarrior", private_key="k", public_key="a0=", assigned_ip="100.169.0.5/32",
                 user_id=alice.id),
        ov=Peer(name="a1", peer_type="roadwarrior", private_key="k", public_key="a1=", assigned_ip="10.60.0.5/32",
                user_id=alice.id, overlay_id=on.id),
        off=Peer(name="a2", peer_type="roadwarrior", private_key="k", public_key="a2=", assigned_ip="10.61.0.5/32",
                 user_id=alice.id, overlay_id=off.id),
        bob=Peer(name="b1", peer_type="roadwarrior", private_key="k", public_key="b1=", assigned_ip="10.60.0.6/32",
                 user_id=bob.id, overlay_id=on.id),
    )
    db.add_all(peers.values())
    db.commit()
    return alice, bob, peers


def test_relay_target_follows_the_device(db):
    alice, bob, p = _relay_world(db)
    port = lambda user, peer: nat.relay_port_for(db, user.id, peer, 51820)  # noqa: E731
    assert port(alice, p["wg0"].id) == 51820
    assert port(alice, p["ov"].id) == 51821
    assert port(alice, p["off"].id) is None  # disabled overlay: refused
    assert port(alice, p["bob"].id) is None  # someone else's device: refused
    assert port(bob, p["bob"].id) == 51821
    p["bob"].is_enabled = False
    db.commit()
    assert port(bob, p["bob"].id) is None
    # Older agents (no peer id): wg0 unless every active device is in one overlay.
    assert port(alice, None) == 51820  # wg0 + overlay devices: as before
    assert port(bob, None) == 51820  # no active device: as before
    p["bob"].is_enabled = True
    db.commit()
    assert port(bob, None) == 51821
    lonely = User(username="carol", password_hash="x")
    db.add(lonely)
    db.commit()
    assert port(lonely, None) == 51820


async def _relay(hello: bytes, route):
    """Two fake WireGuard interfaces (wg0 and wg1) behind the relay; returns (status, reply)."""
    loop = asyncio.get_running_loop()

    def echo(tag):
        class Echo(asyncio.DatagramProtocol):
            def connection_made(self, t):
                self.t = t

            def datagram_received(self, data, addr):
                self.t.sendto(tag + data, addr)
        return Echo

    wg0, _ = await loop.create_datagram_endpoint(echo(b"wg0:"), local_addr=("127.0.0.1", 0))
    wg1, _ = await loop.create_datagram_endpoint(echo(b"wg1:"), local_addr=("127.0.0.1", 0))
    ports = {"wg0": wg0.get_extra_info("sockname")[1], "wg1": wg1.get_extra_info("sockname")[1]}
    server = await nat.serve_relay(0, ports["wg0"], None, lambda t: 7 if t == "good" else None, host="127.0.0.1",
                                   route=(lambda u, pid: route(u, pid, ports)) if route else None)
    port = server.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(hello)
        status = (await reader.readline()).strip()
        if status != b"OK":
            return status, None
        writer.write(struct.pack("!H", 4) + b"ping")
        (size,) = struct.unpack("!H", await asyncio.wait_for(reader.readexactly(2), 3))
        body = await reader.readexactly(size)
        writer.close()
        return status, body
    finally:
        server.close()
        wg0.close()
        wg1.close()


def _route(user_id, peer_id, ports):
    assert user_id == 7
    return {None: ports["wg0"], 1: ports["wg0"], 2: ports["wg1"]}.get(peer_id)


@pytest.mark.parametrize("hello,route,want", [
    (b"NLRELAY1 good\n", None, (b"OK", b"wg0:ping")),  # exactly the old relay
    (b"NLRELAY1 good\n", _route, (b"OK", b"wg0:ping")),  # old agent, new hub
    (b"NLRELAY1 good 1\n", _route, (b"OK", b"wg0:ping")),
    (b"NLRELAY1 good 2\n", _route, (b"OK", b"wg1:ping")),  # overlay device: its own interface
    (b"NLRELAY1 good 3\n", _route, (b"ERR auth", None)),  # not this user's device
    (b"NLRELAY1 forged 2\n", _route, (b"ERR auth", None)),
])
def test_relay_forwards_to_the_device_interface(hello, route, want):
    assert asyncio.run(_relay(hello, route)) == want


def test_relay_target_is_always_loopback():
    seen = []

    async def run():
        class Writer:
            def get_extra_info(self, _):
                return ("203.0.113.9", 1)

            def write(self, data):
                seen.append(data)

            def is_closing(self):
                return False

            def close(self):
                pass

        class Reader:
            async def readline(self):
                return b"NLRELAY1 good 2\n"

            async def readexactly(self, n):
                raise asyncio.IncompleteReadError(b"", n)

        loop = asyncio.get_running_loop()
        real = loop.create_datagram_endpoint

        async def spy(factory, remote_addr=None, **kw):
            seen.append(remote_addr)
            return await real(factory, remote_addr=remote_addr, **kw)

        loop.create_datagram_endpoint = spy
        await nat.handle_relay(Reader(), Writer(), ("127.0.0.1", 51820), lambda t: 7, lambda u, p: 51821)

    asyncio.run(run())
    assert seen == [b"OK\n", ("127.0.0.1", 51821)]


def test_client_settings_tell_agents_the_relay_routes_per_device(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "relay_enabled", True)
    monkeypatch.setattr(settings, "tls_enabled", True)
    body = client.get("/api/v1/client/settings").json()
    assert body["relay_port"] == 7773 and body["relay_peer"] is True
    monkeypatch.setattr(settings, "relay_enabled", False)
    body = client.get("/api/v1/client/settings").json()
    assert body["relay_port"] is None and body["relay_peer"] is False


class _Api:
    host, token, pin, ctx = "hub.example", "tok", "", None

    def __init__(self, settings):
        self.settings = settings

    def authed(self, method, path, body=None):
        return self.settings


def _agent_relay(monkeypatch, settings):
    a = agent.Agent(_Api(settings))
    a.cfg = {"server": {"public_key": "HUB", "endpoint": "hub.example", "listen_port": 51821},
             "metadata": {"peer_id": 42}}
    a.hub_since = 0
    monkeypatch.setattr(agent, "handshakes", lambda: {})
    monkeypatch.setattr(agent, "sh", lambda *a, **k: "")
    made = []
    monkeypatch.setattr(agent, "Relay", lambda api, port, *rest: made.append((port, *rest)) or SimpleNamespace(close=lambda: None))
    a.check_hub_path(now=1000)
    return made


def test_agent_names_its_device_to_hubs_that_route_per_device(monkeypatch):
    assert _agent_relay(monkeypatch, {"relay_port": 7773, "relay_peer": True}) == [(7773, 42)]
    # Older hubs: the hello stays exactly `NLRELAY1 <token>`.
    assert _agent_relay(monkeypatch, {"relay_port": 7773}) == [(7773,)]


def test_agent_relay_hello_carries_the_peer_id():
    sent = []

    class Tls:
        def sendall(self, data):
            sent.append(data)

        def recv(self, n):
            return b"\n" if sent else b""

        def close(self):
            pass

        def settimeout(self, _):
            pass

    api = SimpleNamespace(host="hub", port=1, token="tok", pin="",
                          ctx=SimpleNamespace(wrap_socket=lambda raw, server_hostname: Tls()))
    for peer_id, want in ((42, b"NLRELAY1 tok 42\n"), (None, b"NLRELAY1 tok\n")):
        sent.clear()
        relay = agent.Relay.__new__(agent.Relay)
        relay.api, relay.port, relay.peer_id = api, 7773, peer_id
        import unittest.mock as mock
        with mock.patch.object(agent.socket, "create_connection", lambda *a, **k: object()):
            with pytest.raises(agent.ApiError):  # the fake hub answers an empty line, not OK
                relay._connect()
        assert sent == [want]


def test_stun_ports_never_clash_with_an_overlay(client, admin):
    from app.config import settings
    r = client.post("/api/overlays", json={"name": "X", "subnet": "10.62.0.0/24", "listen_port": settings.stun_port})
    assert r.status_code == 409


# ── 3. Alerts ────────────────────────────────────────────────────────────────

NOW = alert_service.utcnow()


def test_wg_down_per_overlay_interface_and_wg0_key_unchanged():
    out = evaluate(SystemState(now=NOW, wg_up=False, overlays_up={"wg1": False, "wg2": True, "wg3": None},
                               overlay_names={"wg1": "Clientes"}))
    assert [(a.key, a.subject) for a in out] == [("wg_down", "wg0"), ("wg_down:wg1", "wg1")]
    assert out[0].message == "La interfaz WireGuard wg0 está caída"
    assert out[1].message == "La interfaz WireGuard wg1 (red «Clientes») está caída"
    assert all(a.kind == "wg_down" and a.severity == "critical" and a.subject_id is None for a in out)
    assert evaluate(SystemState(now=NOW, wg_up=None, overlays_up={"wg1": None})) == []


def test_interface_state_is_unknown_without_wireguard(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert wg_service.interface_state("wg0") is None

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/wg")
    result = lambda rc, err="": SimpleNamespace(returncode=rc, stderr=err, stdout="")  # noqa: E731
    for rc, err, want in ((0, "", True), (1, "Unable to access interface: No such device", False),
                          (1, "Unable to access interface: Operation not permitted", None)):
        monkeypatch.setattr(wg_service, "_run", lambda cmd, *a, rc=rc, err=err: result(rc, err))
        assert wg_service.interface_state("wg0") is want


def test_wg_down_only_for_interfaces_this_hub_runs(monkeypatch, tmp_path):
    """The old false positive: `wg` present but no interface on a dev/test host."""
    monkeypatch.setattr(alert_service, "_seen_up", set())
    state = {"wg0": False}
    monkeypatch.setattr(wg_service, "interface_state", lambda iface=None: state[iface])
    conf = tmp_path / "wg0.conf"
    assert alert_service.watched_state("wg0", conf) is None  # never up, no config: not a hub
    conf.write_text("[Interface]\n")
    assert alert_service.watched_state("wg0", conf) is False  # a hub whose wg0 failed to come up
    conf.unlink()
    state["wg0"] = True
    assert alert_service.watched_state("wg0", conf) is True
    state["wg0"] = False
    assert alert_service.watched_state("wg0", conf) is False  # was up in this process: now down
    state["wg0"] = None
    assert alert_service.watched_state("wg0", conf) is None


def test_run_once_watches_enabled_overlays(db, monkeypatch, tmp_path):
    from app.config import settings
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "netloom.db"))
    monkeypatch.setattr(settings, "tls_enabled", False)
    monkeypatch.setattr(settings, "wg_config_path", str(tmp_path))
    monkeypatch.setattr(alert_service, "_seen_up", set())
    monkeypatch.setattr(wg_service, "get_peer_statuses", lambda interface="": {})
    monkeypatch.setattr(wg_service, "last_apply_error", None)
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn"))
    db.commit()
    _add_overlay(db, 1, "10.60.0.1/24")
    _add_overlay(db, 2, "10.61.0.1/24")
    _add_overlay(db, 3, "10.62.0.1/24", enabled=False)
    for iface in ("wg0", "wg1", "wg2", "wg3"):
        (tmp_path / f"{iface}.conf").write_text("[Interface]\n")
    live = {"wg0": True, "wg1": False, "wg2": True, "wg3": False}
    monkeypatch.setattr(wg_service, "interface_state", lambda iface=None: live[iface])

    opened, _ = alert_service.run_once(db)
    assert [a.key for a in opened if a.kind == "wg_down"] == ["wg_down:wg1"]  # wg3 is disabled
    live["wg1"] = True
    live["wg0"] = False
    opened, resolved = alert_service.run_once(db)
    assert [a.key for a in opened] == ["wg_down"] and [a.key for a in resolved] == ["wg_down:wg1"]
    assert {a.org_id for a in db.query(Alert).all()} == {DEFAULT_ORG_ID}


def test_overlay_wg_down_is_for_superadmins_only(db):
    acme = Organization(name="Acme", slug="acme")
    db.add(acme)
    db.commit()
    db.add(Alert(key="wg_down:wg1", kind="wg_down", severity="critical", subject="wg1", message="x",
                 created_at=NOW, org_id=DEFAULT_ORG_ID))
    db.commit()
    scope = lambda org, sa: SimpleNamespace(org_id=org, is_superadmin=sa)  # noqa: E731
    q = lambda s: alert_service.scope_alerts(db.query(Alert), s).count()  # noqa: E731
    assert q(scope(None, True)) == 1
    assert q(scope(DEFAULT_ORG_ID, False)) == 0
    assert q(scope(acme.id, False)) == 0


# ── 4. Exit node stays on wg0 ─────────────────────────────────────────────────

def test_overlay_peers_never_become_or_use_the_exit(client, db, admin, hub):
    ov = _overlay(client)
    member = _device(client, "cli", overlay_id=ov["id"])
    prod = _device(client, "prod")
    assert client.put("/api/gateways/exit", json={"peer_id": member["id"]}).status_code == 409
    assert member["id"] not in [c["peer_id"] for c in client.get("/api/gateways").json()["exit_candidates"]]
    assert db.query(ServerConfig).first().exit_peer_id is None

    # Even if the row says so (old data, direct edit), nothing reaches the kernel or the client.
    hub.exit_peer_id = member["id"]
    db.commit()
    assert exit_service.exit_peer(db) is None
    assert exit_service.plan(exit_service.exit_peer(db), "wg0") == exit_service.plan(None, "wg0")
    assert all("0.0.0.0/0" not in " ".join(c) for c in exit_service.plan(None, "wg0"))
    view = overlay_service.server_view(db, db.get(Peer, member["id"]))
    assert view.exit_peer_id is None
    assert "0.0.0.0/0" not in overlay_service.server_config_text(db, db.get(Overlay, ov["id"]))

    # A wg0 exit is unaffected and never shows up in the overlay.
    assert client.put("/api/gateways/exit", json={"peer_id": prod["id"]}).status_code == 200
    assert exit_service.exit_peer(db).id == prod["id"]
    assert "0.0.0.0/0" not in overlay_service.server_config_text(db, db.get(Overlay, ov["id"]))
    assert view.exit_peer_id is None
