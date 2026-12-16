"""A tiny MaxMind DB writer for tests only: an IPv6 country database (like GeoLite2-Country)
with a few networks. Format: https://maxmind.github.io/MaxMind-DB/ (record size 24)."""
from __future__ import annotations

import ipaddress
import struct


def _ctrl(type_: int, size: int) -> bytes:
    assert size < 29
    if type_ <= 7:
        return bytes([(type_ << 5) | size])
    return bytes([size, type_ - 7])  # extended type


def _uint(type_: int, value: int) -> bytes:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big") if value else b""
    return _ctrl(type_, len(raw)) + raw


def encode(value) -> bytes:
    if isinstance(value, str):
        raw = value.encode()
        return _ctrl(2, len(raw)) + raw
    if isinstance(value, dict):
        out = _ctrl(7, len(value))
        for k, v in value.items():
            out += encode(k) + encode(v)
        return out
    if isinstance(value, list):
        return _ctrl(11, len(value)) + b"".join(encode(v) for v in value)
    if isinstance(value, tuple):  # ("u16", n) / ("u32", n) / ("u64", n)
        kind, n = value
        return _uint({"u16": 5, "u32": 6, "u64": 9}[kind], n)
    raise TypeError(value)


def write(path, networks: dict[str, str], build_epoch: int = 1_765_843_200,
          database_type: str = "GeoLite2-Country") -> None:
    """``networks``: ``{"203.0.113.0/24": "AR", "2001:db8::/32": "UY"}``. IPv4 networks live under
    ``::/96`` (``::a.b.c.d``), as in MaxMind's databases."""
    data = b""
    offsets = {}
    for country in sorted(set(networks.values())):
        offsets[country] = len(data)
        data += encode({"country": {"iso_code": country, "names": {"en": country}}})
    nodes: list[list] = [[None, None]]
    # Shorter prefixes first: a longer one inside them splits their record (nested networks work).
    for cidr, country in sorted(networks.items(), key=lambda kv: ipaddress.ip_network(kv[0]).prefixlen
                                + (96 if ipaddress.ip_network(kv[0]).version == 4 else 0)):
        net = ipaddress.ip_network(cidr)
        if net.version == 4:
            bits, plen = int(net.network_address), net.prefixlen + 96
        else:
            bits, plen = int(net.network_address), net.prefixlen
        node = 0
        for i in range(plen):
            bit = (bits >> (127 - i)) & 1
            if i == plen - 1:
                nodes[node][bit] = ("data", offsets[country])
                break
            nxt = nodes[node][bit]
            if not (isinstance(nxt, tuple) and nxt[0] == "node"):
                nodes.append([nxt, nxt])  # an enclosing network's data goes down both sides
                nodes[node][bit] = ("node", len(nodes) - 1)
            node = nodes[node][bit][1]
    count = len(nodes)

    def record(r) -> int:
        if r is None:
            return count
        kind, n = r
        return n if kind == "node" else count + 16 + n

    tree = b"".join(struct.pack(">I", record(a))[1:] + struct.pack(">I", record(b))[1:] for a, b in nodes)
    meta = encode({
        "binary_format_major_version": ("u16", 2), "binary_format_minor_version": ("u16", 0),
        "build_epoch": ("u64", build_epoch), "database_type": database_type,
        "description": {"en": "NetLoom test database"}, "ip_version": ("u16", 6),
        "languages": ["en"], "node_count": ("u32", count), "record_size": ("u16", 24),
    })
    with open(path, "wb") as fh:
        fh.write(tree + b"\x00" * 16 + data + b"\xab\xcd\xefMaxMind.com" + meta)
