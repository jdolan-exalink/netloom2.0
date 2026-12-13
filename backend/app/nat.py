"""NAT traversal helpers run by the server process.

* STUN (RFC 5389 Binding only) on UDP `stun_port` and `stun_port + 1`. An agent asks
  both from one socket: the same mapped port twice means its NAT keeps one mapping
  per socket (direct links can work); two different ports mean a symmetric NAT.
* WireGuard relay over TLS (TCP `relay_port`, default 7773; 443 works too) for
  networks that block UDP. Frames are a 2-byte big-endian length plus one
  WireGuard datagram. The first line authenticates with a client API access token;
  traffic only ever goes to the local WireGuard port, so the relay is not an open proxy.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import ssl
import struct
import threading

logger = logging.getLogger(__name__)

MAGIC = 0x2112A442
BINDING_REQUEST = 0x0001
BINDING_SUCCESS = 0x0101
XOR_MAPPED_ADDRESS = 0x0020
MAX_FRAME = 65535
RELAY_HELLO = b"NLRELAY1 "


# ── STUN ─────────────────────────────────────────────────────────────────────

def stun_response(data: bytes, addr: tuple[str, int]) -> bytes | None:
    """Binding success with XOR-MAPPED-ADDRESS for a Binding request; None for anything else."""
    if len(data) < 20:
        return None
    msg_type, length, cookie = struct.unpack("!HHI", data[:8])
    txid = data[8:20]
    if msg_type != BINDING_REQUEST or cookie != MAGIC or length != len(data) - 20:
        return None
    ip = ipaddress.ip_address(addr[0])
    if ip.version == 4 or (ip.version == 6 and ip.ipv4_mapped):
        v4 = ip.ipv4_mapped if ip.version == 6 else ip
        family, raw = 0x01, int(v4).to_bytes(4, "big")
        xip = bytes(a ^ b for a, b in zip(raw, struct.pack("!I", MAGIC)))
    else:
        family, raw = 0x02, ip.packed
        key = struct.pack("!I", MAGIC) + txid
        xip = bytes(a ^ b for a, b in zip(raw, key))
    xport = addr[1] ^ (MAGIC >> 16)
    value = struct.pack("!BBH", 0, family, xport) + xip
    attr = struct.pack("!HH", XOR_MAPPED_ADDRESS, len(value)) + value
    return struct.pack("!HHI", BINDING_SUCCESS, len(attr), MAGIC) + txid + attr


def _serve_stun(port: int, family: int = socket.AF_INET) -> None:
    sock = socket.socket(family, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if family == socket.AF_INET6:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    sock.bind(("::" if family == socket.AF_INET6 else "0.0.0.0", port))
    while True:
        try:
            data, addr = sock.recvfrom(2048)
            reply = stun_response(data, addr)
            if reply:
                sock.sendto(reply, addr)
        except OSError as e:  # keep serving
            logger.warning("stun %s: %s", port, e)


def _guarded(port: int, family: int) -> None:
    try:
        _serve_stun(port, family)
    except OSError as e:  # port taken or no IPv6 on this host
        print(f"==> STUN on udp {port} ({'IPv6' if family == socket.AF_INET6 else 'IPv4'}) unavailable: {e}")


def start_stun(port: int) -> None:
    """IPv4 and, when the host has it, IPv6, on port and port + 1."""
    for p in (port, port + 1):
        for family in (socket.AF_INET, socket.AF_INET6):
            threading.Thread(target=_guarded, args=(p, family), daemon=True, name=f"stun-{p}-{family}").start()
    print(f"==> STUN on udp {port} and {port + 1}")


# ── Relay ────────────────────────────────────────────────────────────────────

class _ToWireGuard(asyncio.DatagramProtocol):
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer

    def datagram_received(self, data: bytes, addr) -> None:
        if len(data) <= MAX_FRAME and not self.writer.is_closing():
            self.writer.write(struct.pack("!H", len(data)) + data)


async def handle_relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, wg_addr: tuple[str, int],
                       verify) -> None:
    """One agent connection: authenticate, then shuttle frames <-> one UDP socket to WireGuard."""
    peer = writer.get_extra_info("peername")
    transport = None
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=10)
        if not line.startswith(RELAY_HELLO) or verify(line[len(RELAY_HELLO):].strip().decode(errors="replace")) is None:
            writer.write(b"ERR auth\n")
            return
        writer.write(b"OK\n")
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(lambda: _ToWireGuard(writer), remote_addr=wg_addr)
        logger.info("relay: %s connected", peer)
        while True:
            head = await reader.readexactly(2)
            (size,) = struct.unpack("!H", head)
            transport.sendto(await reader.readexactly(size))
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ssl.SSLError):
        pass
    finally:
        if transport:
            transport.close()
        writer.close()
        logger.info("relay: %s closed", peer)


async def serve_relay(port: int, wg_port: int, ssl_ctx: ssl.SSLContext | None, verify, host: str = "0.0.0.0"):
    return await asyncio.start_server(
        lambda r, w: handle_relay(r, w, ("127.0.0.1", wg_port), verify), host, port, ssl=ssl_ctx)


def start_relay(port: int, wg_port: int, cert: str, key: str) -> None:
    from app.services.auth_service import CLIENT, verify_token

    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)

    def run() -> None:
        loop = asyncio.new_event_loop()
        server = loop.run_until_complete(serve_relay(port, wg_port, ctx, lambda tok: verify_token(tok, CLIENT)))
        print(f"==> WireGuard relay on tls://0.0.0.0:{port}")
        loop.run_until_complete(server.serve_forever())

    threading.Thread(target=run, daemon=True, name="wg-relay").start()
