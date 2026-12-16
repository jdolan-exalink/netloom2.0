"""NAT traversal helpers run by the server process.

* STUN (RFC 5389 Binding only) on UDP `stun_port` and `stun_port + 1`. An agent asks
  both from one socket: the same mapped port twice means its NAT keeps one mapping
  per socket (direct links can work); two different ports mean a symmetric NAT.
* WireGuard relay over TLS (TCP `relay_port`, default 7773; 443 works too) for
  networks that block UDP. Frames are a 2-byte big-endian length plus one
  WireGuard datagram. The first line authenticates with a client API access token
  (`NLRELAY1 <token>`, optionally followed by the agent's peer id). Traffic only ever goes
  to a local WireGuard port on 127.0.0.1, so the relay is not an open proxy: wg0's port, or
  the port of the overlay (wg1, ...) the agent's device belongs to (docs/MULTI-NETWORK.md).
  STUN is interface-agnostic and serves agents of every overlay as is.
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
RELAY_SEEN_EVERY = 300  # seconds between "this device is still at this address" while relayed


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


def parse_hello(line: bytes) -> tuple[str, int | None] | None:
    """(token, peer id or None) of `NLRELAY1 <token>[ <peer id>]`; None if it isn't a hello."""
    if not line.startswith(RELAY_HELLO):
        return None
    parts = line[len(RELAY_HELLO):].strip().decode(errors="replace").split()
    if not parts or len(parts) > 2:
        return None
    if len(parts) == 2:
        if not parts[1].isdigit():
            return None
        return parts[0], int(parts[1])
    return parts[0], None


async def handle_relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, wg_addr: tuple[str, int],
                       verify, route=None, seen=None) -> None:
    """One agent connection: authenticate, then shuttle frames <-> one UDP socket to WireGuard.

    `seen(user_id, peer_id, (ip, port))` (blocking, run in a worker thread) records the TCP peer as
    the device's public source IP (posture checks by location / network): on connect and every
    RELAY_SEEN_EVERY seconds while frames flow. WireGuard itself only sees 127.0.0.1 here.

    `route(user_id, peer_id)` (blocking, run in a worker thread) picks the local WireGuard
    port for that agent; None refuses the session. Without it every agent goes to `wg_addr`.
    The host part is always 127.0.0.1.
    """
    peer = writer.get_extra_info("peername")
    transport = None
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=10)
        hello = parse_hello(line)
        user_id = verify(hello[0]) if hello else None
        target = wg_addr
        if user_id is not None and route is not None:
            port = await asyncio.get_running_loop().run_in_executor(None, route, user_id, hello[1])
            target = ("127.0.0.1", port) if port else None
        if user_id is None or target is None:
            writer.write(b"ERR auth\n")
            return
        writer.write(b"OK\n")
        loop = asyncio.get_running_loop()
        last_seen = None

        async def note() -> None:
            nonlocal last_seen
            last_seen = loop.time()
            if seen is not None and peer:
                try:
                    await loop.run_in_executor(None, seen, user_id, hello[1], peer)
                except Exception as e:  # noqa: BLE001  never drops the session
                    logger.warning("relay: recording the source of %s failed: %s", peer, e)

        await note()
        transport, _ = await loop.create_datagram_endpoint(lambda: _ToWireGuard(writer), remote_addr=target)
        logger.info("relay: %s connected", peer)
        while True:
            head = await reader.readexactly(2)
            (size,) = struct.unpack("!H", head)
            transport.sendto(await reader.readexactly(size))
            if loop.time() - last_seen >= RELAY_SEEN_EVERY:
                await note()
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ssl.SSLError):
        pass
    finally:
        if transport:
            transport.close()
        writer.close()
        logger.info("relay: %s closed", peer)


async def serve_relay(port: int, wg_port: int, ssl_ctx: ssl.SSLContext | None, verify, host: str = "0.0.0.0",
                      route=None, seen=None):
    return await asyncio.start_server(
        lambda r, w: handle_relay(r, w, ("127.0.0.1", wg_port), verify, route, seen), host, port, ssl=ssl_ctx)


def relay_seen(db, user_id: int, peer_id: int | None, addr, now=None) -> None:
    """A relayed agent connected from ``addr``: that is its device's public source IP, seen by the
    hub itself (source "relay", like a WireGuard endpoint). Without a peer id (older agents): the
    user's only active device. Re-evaluates its posture checks when the address changed."""
    from app.models.peer import Peer
    from app.services import posture_service

    q = db.query(Peer).filter(Peer.user_id == user_id, Peer.peer_type == "roadwarrior",
                              Peer.revoked_at.is_(None), Peer.is_enabled == True)  # noqa: E712
    if peer_id is not None:
        q = q.filter(Peer.id == peer_id)
    peers = q.all()
    if len(peers) != 1:
        return
    peer = peers[0]
    now = now or posture_service._utcnow()
    moved = posture_service.note_public_ip(peer, addr[0] if addr else None, "relay", now,
                                           posture_service.tunnel_networks(db))
    db.commit()
    if moved and posture_service.source_matters(db, peer):
        posture_service.refresh(db, [peer], now)


def relay_port_for(db, user_id: int, peer_id: int | None, default_port: int) -> int | None:
    """The local WireGuard port a relayed agent talks to.

    * With a peer id (current agents): that device must belong to the token's user and be
      enabled; wg0 devices get `default_port`, overlay devices their overlay's port (None while
      the overlay is disabled or gone, which refuses the session).
    * Without one (older agents): the overlay port when all the user's active devices sit in
      the same enabled overlay, else `default_port`, exactly as before overlays existed.
    """
    from app.models.overlay import Overlay
    from app.models.peer import Peer

    def port_of(p: Peer) -> int | None:
        if p.overlay_id is None:
            return default_port
        ov = db.get(Overlay, p.overlay_id)
        return ov.listen_port if ov is not None and ov.enabled else None

    if peer_id is not None:
        p = db.query(Peer).filter(Peer.id == peer_id, Peer.user_id == user_id).first()
        if p is None or not p.is_enabled or p.revoked_at is not None or p.peer_type == "server":
            return None
        return port_of(p)
    peers = db.query(Peer).filter(Peer.user_id == user_id, Peer.is_enabled == True,  # noqa: E712
                                  Peer.revoked_at.is_(None), Peer.peer_type != "server").all()
    ports = {port_of(p) for p in peers} - {None}
    return ports.pop() if len(ports) == 1 else default_port


def start_relay(port: int, wg_port: int, cert: str, key: str) -> None:
    from app.database import SessionLocal
    from app.services.auth_service import CLIENT, verify_token

    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)

    def route(user_id: int, peer_id: int | None) -> int | None:
        try:
            with SessionLocal() as db:
                return relay_port_for(db, user_id, peer_id, wg_port)
        except Exception as e:  # noqa: BLE001 — database trouble: behave as before overlays
            logger.warning("relay: %s", e)
            return wg_port if peer_id is None else None

    def seen(user_id: int, peer_id: int | None, addr) -> None:
        with SessionLocal() as db:
            relay_seen(db, user_id, peer_id, addr)

    def run() -> None:
        loop = asyncio.new_event_loop()
        server = loop.run_until_complete(serve_relay(port, wg_port, ctx, lambda tok: verify_token(tok, CLIENT),
                                                     route=route, seen=seen))
        print(f"==> WireGuard relay on tls://0.0.0.0:{port}")
        loop.run_until_complete(server.serve_forever())

    threading.Thread(target=run, daemon=True, name="wg-relay").start()
