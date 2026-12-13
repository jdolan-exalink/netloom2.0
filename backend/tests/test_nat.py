"""NAT traversal: STUN responder, WireGuard-over-TLS relay, NAT-aware mesh offers."""
import asyncio
import ipaddress
import socket
import struct
import sys
from pathlib import Path

import pytest

from app import nat
from app.services import mesh_service

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
import netloom_mesh_agent as agent  # noqa: E402

TXID = bytes(range(12))


def binding() -> bytes:
    return struct.pack("!HHI", 1, 0, nat.MAGIC) + TXID


@pytest.mark.parametrize("addr", [("203.0.113.7", 40123), ("2001:db8::42", 51821), ("::ffff:198.51.100.9", 1)])
def test_stun_reply_round_trips_through_the_agent_parser(addr):
    reply = nat.stun_response(binding(), addr)
    ip, port = agent.parse_stun(reply, TXID)
    want = ipaddress.ip_address(addr[0])
    want = want.ipv4_mapped or want if want.version == 6 else want
    assert (ipaddress.ip_address(ip), port) == (want, addr[1])


@pytest.mark.parametrize("data", [b"", b"x" * 19, struct.pack("!HHI", 1, 0, 0) + TXID,
                                  struct.pack("!HHI", 0x0111, 0, nat.MAGIC) + TXID, binding() + b"junk"])
def test_stun_ignores_anything_but_a_well_formed_binding_request(data):
    assert nat.stun_response(data, ("203.0.113.7", 1)) is None


def test_agent_parser_rejects_another_transaction():
    assert agent.parse_stun(nat.stun_response(binding(), ("203.0.113.7", 1)), bytes(12)) is None


def test_stun_server_answers_a_real_udp_probe():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    import threading
    threading.Thread(target=nat._serve_stun, args=(port,), daemon=True).start()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
        c.bind(("127.0.0.1", 0))
        assert agent.stun_mapped(c, ("127.0.0.1", port), timeout=1) == ("127.0.0.1", c.getsockname()[1])


@pytest.mark.parametrize("first,second,want", [
    (("1.2.3.4", 5000), ("1.2.3.4", 5000), "cone"),
    (("1.2.3.4", 5000), ("1.2.3.4", 5001), "symmetric"),
    (None, None, "blocked"),
    (("1.2.3.4", 5000), None, "unknown"),
])
def test_agent_classifies_its_nat(monkeypatch, first, second, want):
    answers = iter([first, second])
    monkeypatch.setattr(agent, "stun_mapped", lambda *_a, **_k: next(answers))
    assert agent.nat_type("127.0.0.1", 3478) == want


def test_no_stun_port_means_unknown():
    assert agent.nat_type("127.0.0.1", None) == "unknown"


@pytest.mark.parametrize("a,b,ok", [
    ("cone", "symmetric", True), ("unknown", "unknown", True), ("symmetric", "symmetric", False),
    ("blocked", "cone", False), ("cone", "blocked", False),
])
def test_mesh_skips_pairs_that_cannot_punch_through(a, b, ok):
    assert mesh_service.nat_allows(a, b) is ok


def test_relayed_endpoints_are_not_offered():
    assert mesh_service._is_loopback("127.0.0.1:40000")
    assert mesh_service._is_loopback("[::1]:40000")
    assert not mesh_service._is_loopback("203.0.113.7:51821")


# ── Relay ───────────────────────────────────────────────────────────────────

async def _relay_roundtrip(token: str):
    """A fake WireGuard (UDP echo) behind the relay; returns what the client got back."""
    loop = asyncio.get_running_loop()

    class Echo(asyncio.DatagramProtocol):
        def connection_made(self, t):
            self.t = t

        def datagram_received(self, data, addr):
            self.t.sendto(b"pong:" + data, addr)

    wg, _ = await loop.create_datagram_endpoint(Echo, local_addr=("127.0.0.1", 0))
    wg_port = wg.get_extra_info("sockname")[1]
    server = await nat.serve_relay(0, wg_port, None, lambda t: 7 if t == "good" else None, host="127.0.0.1")
    port = server.sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(nat.RELAY_HELLO + token.encode() + b"\n")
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
        wg.close()


def test_relay_forwards_frames_to_wireguard_and_back():
    assert asyncio.run(_relay_roundtrip("good")) == (b"OK", b"pong:ping")


def test_relay_refuses_without_a_valid_session():
    assert asyncio.run(_relay_roundtrip("forged")) == (b"ERR auth", None)


def test_client_settings_advertise_stun_and_relay(client):
    body = client.get("/api/v1/client/settings").json()
    assert body["stun_port"] == 3478
    assert "relay_port" in body


# ── Agent hub path ───────────────────────────────────────────────────────────

class _Api:
    host, token, pin, ctx = "hub.example", "tok", "", None

    def __init__(self, relay_port=7773):
        self.relay_port = relay_port

    def authed(self, method, path, body=None):
        assert path == "/settings"
        return {"relay_port": self.relay_port, "stun_port": 3478}


def _agent(monkeypatch, handshake: int, relay_port=7773):
    a = agent.Agent(_Api(relay_port))
    a.cfg = {"server": {"public_key": "HUB", "endpoint": "hub.example", "listen_port": 51820}}
    monkeypatch.setattr(agent, "handshakes", lambda: {"HUB": handshake})
    calls = []
    monkeypatch.setattr(agent, "sh", lambda *args, **_k: calls.append(args) or "")
    made = []
    monkeypatch.setattr(agent, "Relay", lambda api, port: made.append(port) or type("R", (), {"close": lambda s: None})())
    return a, calls, made


def test_agent_switches_to_the_relay_after_a_minute_without_hub_handshake(monkeypatch):
    a, calls, made = _agent(monkeypatch, handshake=0)
    a.hub_since = 1000
    a.check_hub_path(now=1030)
    assert not made
    a.check_hub_path(now=1061)
    assert made == [7773]
    assert calls[-1][-2:] == ("endpoint", "127.0.0.1:51829")
    # Still nothing through the relay: back to plain UDP to try again.
    a.check_hub_path(now=1130)
    assert a.relay is None
    assert calls[-1][-2:] == ("endpoint", "hub.example:51820")


def test_agent_keeps_udp_while_the_hub_answers(monkeypatch):
    a, _calls, made = _agent(monkeypatch, handshake=1000)
    a.hub_since = 0
    a.check_hub_path(now=1100)
    assert not made and a.hub_since == 1100


def test_agent_does_not_relay_when_the_server_offers_none(monkeypatch):
    a, _calls, made = _agent(monkeypatch, handshake=0, relay_port=None)
    a.hub_since = 0
    a.check_hub_path(now=1000)
    assert not made
