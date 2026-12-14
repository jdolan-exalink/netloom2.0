#!/usr/bin/env python3
r"""NetLoom agent — reference implementation (Linux full, Windows/macOS hub only).

Connects the device to the NetLoom hub and, when the server enables mesh, sets up direct
WireGuard links to the devices it is allowed to reach. If a direct link gets no handshake,
it is removed and traffic keeps going through the hub. Contract: docs/superpowers/specs/
2026-12-01-mesh-design.md. Needs root, `wg` and `ip`. Standard library only.

Windows and macOS run in "hub only" mode (no mesh, relay, local firewall or exit node): the
agent renders a wg-quick style netloom.conf and drives the official WireGuard for Windows
(`wireguard.exe /installtunnelservice`) or Homebrew's wireguard-tools (`wg-quick up`).
There the settings below can also live in agent.env inside the state folder
(%ProgramData%\NetLoom on Windows, /Library/Application Support/NetLoom on macOS).
See docs/AGENTS.md.

Environment:
  NETLOOM_URL         https://server:7772              (client API)
  NETLOOM_USER / NETLOOM_PASSWORD                       device owner's credentials, or
  NETLOOM_ENROLL_KEY  enrollment key (nlek_...) for unattended machines: used once to join,
                      then the session lives in NETLOOM_STATE and renews itself.
  NETLOOM_STATE       session file (default /var/lib/netloom/agent.json, mode 0600; Windows
                      %ProgramData%\NetLoom\agent.json; macOS /Library/Application Support/NetLoom/agent.json)
  NETLOOM_KEY_FILE    WireGuard private key generated here (default: private.key next to NETLOOM_STATE,
                      mode 0600). Only the public key is sent; the server never sees the private one.
  NETLOOM_KEY_ROTATE_DAYS  rotate that key every N days (default 30, 0 = never)
  NETLOOM_SERVER_KEYS=1    legacy: let the server generate the key pair instead
  NETLOOM_CERT_SHA256 optional SHA-256 fingerprint of the server certificate (pinning).
                      Checked right after the TLS handshake, before anything is sent.
  NETLOOM_INSECURE=1  skip TLS verification (lab only)
  NETLOOM_IFACE       wg interface name (default wg-netloom)
  NETLOOM_LISTEN_PORT local WireGuard port (default 51821)
  NETLOOM_RELAY=0     never tunnel WireGuard over TLS, even when UDP to the hub is blocked
  NETLOOM_LOCAL_FIREWALL=0  do not filter inbound mesh traffic with nftables (then the server
                      only offers direct links that are open on every port in both directions)
  NETLOOM_LOG         also append the log to this file (the Windows installer sets it)
  NETLOOM_WG_DIR      Windows: folder of wireguard.exe / wg.exe (default C:\Program Files\WireGuard)
  NETLOOM_WG_CONF_DIR macOS: where netloom.conf goes (default /opt/homebrew/etc/wireguard on Apple
                      Silicon, /usr/local/etc/wireguard on Intel)
"""
from __future__ import annotations

import hashlib
import ipaddress
import ntpath
import re
import shutil
import http.client
import json
import os
import secrets
import signal
import socket
import ssl
import struct
import threading
import subprocess
import sys
import time
import urllib.parse

def platform_name(plat: str | None = None) -> str:
    """linux (full agent), windows or macos (hub only)."""
    plat = plat if plat is not None else sys.platform
    if plat.startswith("win"):
        return "windows"
    if plat == "darwin":
        return "macos"
    return "linux"


def state_dir(name: str | None = None, env=None) -> str:
    """Where the session, key and (Windows/macOS) agent.env live."""
    name = name or platform_name()
    env = os.environ if env is None else env
    if name == "windows":
        return ntpath.join(env.get("ProgramData") or r"C:\ProgramData", "NetLoom")
    if name == "macos":
        return "/Library/Application Support/NetLoom"
    return "/var/lib/netloom"


def _state_join(name: str, *parts: str) -> str:
    return (ntpath.join if name == "windows" else os.path.join)(state_dir(name), *parts)


ENV_LINE = re.compile(r"^(NETLOOM_[A-Z0-9_]+)=(.*)$")


def load_env_file(path: str, environ=None) -> int:
    """KEY=VALUE lines (NETLOOM_* only) for services that have no EnvironmentFile (Windows task,
    launchd). Variables already set win. Returns how many were taken."""
    environ = os.environ if environ is None else environ
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return 0
    n = 0
    for line in lines:
        m = ENV_LINE.match(line.strip())
        if m and m.group(1) not in environ:
            environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")
            n += 1
    return n


PLATFORM = platform_name()
if PLATFORM != "linux":  # Linux services get their variables from systemd's EnvironmentFile
    load_env_file(os.environ.get("NETLOOM_ENV_FILE") or _state_join(PLATFORM, "agent.env"))

BASE = os.environ.get("NETLOOM_URL", "").rstrip("/")
URL = BASE + "/api/v1/client"
IFACE = os.environ.get("NETLOOM_IFACE", "wg-netloom")
PORT = int(os.environ.get("NETLOOM_LISTEN_PORT", "51821"))
TICK = 10
STATE_PATH = os.environ.get("NETLOOM_STATE", _state_join(PLATFORM, "agent.json"))
KEY_PATH = os.environ.get("NETLOOM_KEY_FILE", os.path.join(os.path.dirname(STATE_PATH) or ".", "private.key"))
ROTATE_DAYS = float(os.environ.get("NETLOOM_KEY_ROTATE_DAYS", "30"))
DIRECT_TIMEOUT = 20      # seconds without handshake before trying the next endpoint
BACKOFF = 60             # seconds before retrying a peer that fell back to the hub
HANDSHAKE_FRESH = 180
FWMARK = 51820           # full tunnel: the hub tunnel's own packets carry this mark
FULL_TABLE = 51820       # routing table holding the default route through the tunnel
DEFAULTS = {"0.0.0.0/0", "::/0"}
VERSION = "0.4"
RELAY_AFTER = 60         # seconds without a hub handshake before switching to the TLS relay
RELAY_LOCAL = ("127.0.0.1", 51829)
NAT_EVERY = 600          # seconds between STUN checks


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    path = os.environ.get("NETLOOM_LOG")  # Windows: a Scheduled Task has nowhere to show stdout
    if path:
        try:
            if os.path.exists(path) and os.path.getsize(path) > 5_000_000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass


def sh(*args: str, input: str | None = None, check: bool = True) -> str:
    r = subprocess.run(list(args), input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


UA_OS = {"linux": "Linux", "windows": "Windows", "macos": "macOS"}


def hostname() -> str:
    return os.uname().nodename if hasattr(os, "uname") else socket.gethostname()


class ApiError(Exception):
    def __init__(self, code: int, detail: str = "") -> None:
        super().__init__(f"HTTP {code} {detail}".strip())
        self.code = code


class PinMismatch(Exception):
    pass


# ── NAT traversal ───────────────────────────────────────────────────────────────

STUN_MAGIC = 0x2112A442


def stun_mapped(sock: socket.socket, server: tuple[str, int], timeout: float = 2.0) -> tuple[str, int] | None:
    """One RFC 5389 Binding request; returns the public (ip, port) the server saw."""
    txid = secrets.token_bytes(12)
    sock.settimeout(timeout)
    for _ in range(2):
        sock.sendto(struct.pack("!HHI", 1, 0, STUN_MAGIC) + txid, server)
        try:
            data, _ = sock.recvfrom(2048)
        except (socket.timeout, OSError):
            continue
        return parse_stun(data, txid)
    return None


def parse_stun(data: bytes, txid: bytes) -> tuple[str, int] | None:
    if len(data) < 20 or data[8:20] != txid or struct.unpack("!H", data[:2])[0] != 0x0101:
        return None
    i = 20
    while i + 4 <= len(data):
        kind, size = struct.unpack("!HH", data[i:i + 4])
        val = data[i + 4:i + 4 + size]
        if kind == 0x0020 and len(val) >= 8:
            port = struct.unpack("!H", val[2:4])[0] ^ (STUN_MAGIC >> 16)
            if val[1] == 1:
                ip = ipaddress.IPv4Address(bytes(a ^ b for a, b in zip(val[4:8], struct.pack("!I", STUN_MAGIC))))
            else:
                key = struct.pack("!I", STUN_MAGIC) + txid
                ip = ipaddress.IPv6Address(bytes(a ^ b for a, b in zip(val[4:20], key)))
            return str(ip), port
        i += 4 + size + (-size % 4)
    return None


def nat_type(host: str, port: int | None) -> str:
    """cone: one public port per socket (hole punching works); symmetric: a new port per destination;
    blocked: no UDP answer at all; unknown: the server runs no STUN."""
    if not port:
        return "unknown"
    try:
        addr = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
    except OSError:
        return "unknown"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        a = stun_mapped(sock, (addr, port))
        b = stun_mapped(sock, (addr, port + 1)) if a else None
    if not a:
        return "blocked"
    if not b:
        return "unknown"
    return "cone" if a[1] == b[1] else "symmetric"


class Relay:
    """WireGuard over TLS when UDP to the hub is blocked: wg talks to 127.0.0.1:51829, each datagram
    travels as a 2-byte length + payload on one TLS connection to the hub's relay port."""

    def __init__(self, api: "Api", port: int, peer_id: int | None = None) -> None:
        self.api, self.port = api, port
        self.peer_id = peer_id  # tells the hub which interface (wg0 or an overlay) to forward to
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(RELAY_LOCAL)
        self.wg_addr: tuple[str, int] | None = None
        self.tls: ssl.SSLSocket | None = None
        self.running = True
        threading.Thread(target=self._uplink, daemon=True, name="relay-up").start()

    def _connect(self) -> ssl.SSLSocket:
        raw = socket.create_connection((self.api.host, self.port), timeout=15)
        tls = self.api.ctx.wrap_socket(raw, server_hostname=self.api.host)
        if self.api.pin:
            der = tls.getpeercert(binary_form=True)
            if not der or hashlib.sha256(der).hexdigest() != self.api.pin:
                tls.close()
                raise PinMismatch("relay certificate fingerprint does not match NETLOOM_CERT_SHA256")
        suffix = f" {self.peer_id}".encode() if self.peer_id else b""
        tls.sendall(b"NLRELAY1 " + self.api.token.encode() + suffix + b"\n")
        line = b""
        while not line.endswith(b"\n") and len(line) < 64:
            chunk = tls.recv(1)
            if not chunk:
                break
            line += chunk
        if line.strip() != b"OK":
            tls.close()
            raise ApiError(401, "relay refused the session")
        tls.settimeout(None)
        threading.Thread(target=self._downlink, args=(tls,), daemon=True, name="relay-down").start()
        log(f"relay connected to {self.api.host}:{self.port}")
        return tls

    def _uplink(self) -> None:
        while self.running:
            try:
                data, addr = self.udp.recvfrom(65535)
            except OSError:
                return
            self.wg_addr = addr
            try:
                if self.tls is None:
                    self.tls = self._connect()
                self.tls.sendall(struct.pack("!H", len(data)) + data)
            except Exception as e:  # noqa: BLE001 — drop the datagram, reconnect on the next one
                log(f"relay: {e}")
                self._drop()
                time.sleep(2)

    def _downlink(self, tls: ssl.SSLSocket) -> None:
        buf = b""
        try:
            while self.running:
                chunk = tls.recv(65535)
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= 2:
                    (size,) = struct.unpack("!H", buf[:2])
                    if len(buf) < 2 + size:
                        break
                    if self.wg_addr:
                        self.udp.sendto(buf[2:2 + size], self.wg_addr)
                    buf = buf[2 + size:]
        except OSError:
            pass
        if self.tls is tls:
            self._drop()

    def _drop(self) -> None:
        tls, self.tls = self.tls, None
        if tls:
            try:
                tls.close()
            except OSError:
                pass

    def close(self) -> None:
        self.running = False
        self._drop()
        self.udp.close()


class Api:
    """Client API over HTTPS. With a pin, the certificate is checked before any byte is sent."""

    def __init__(self, url: str = URL) -> None:
        parts = urllib.parse.urlsplit(url)
        self.scheme, self.host, self.port = parts.scheme, parts.hostname or "", parts.port
        self.prefix = parts.path.rstrip("/")
        self.token = ""
        self.refresh_token = ""
        self.state_path = STATE_PATH
        self.public_key = ""  # set by the Agent when the device manages its own key
        self._load_state()
        self.pin = os.environ.get("NETLOOM_CERT_SHA256", "").replace(":", "").lower()
        self.ctx = ssl.create_default_context()
        if os.environ.get("NETLOOM_INSECURE") == "1" or self.pin:
            # With a pin the fingerprint replaces CA validation (self-signed server cert).
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE

    def _connect(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                self.host, self.port or 443, context=self.ctx, timeout=15)
        else:
            conn = http.client.HTTPConnection(self.host, self.port or 80, timeout=15)
        conn.connect()
        if self.pin:
            der = conn.sock.getpeercert(binary_form=True) if self.scheme == "https" else None
            if not der or hashlib.sha256(der).hexdigest() != self.pin:
                conn.close()
                raise PinMismatch("server certificate fingerprint does not match NETLOOM_CERT_SHA256")
        return conn

    def call(self, method: str, path: str, body: dict | None = None, auth: bool = True):
        conn = self._connect()
        try:
            headers = {"Content-Type": "application/json", "User-Agent": f"NetLoomMeshAgent/{VERSION} ({UA_OS[PLATFORM]})"}
            if auth and self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            data = json.dumps(body) if body is not None else None
            conn.request(method, self.prefix + path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status >= 400:
                raise ApiError(resp.status, raw[:200].decode(errors="replace"))
            return json.loads(raw) if raw else None
        finally:
            conn.close()

    def _load_state(self) -> None:
        try:
            with open(self.state_path, encoding="utf-8") as f:
                self.refresh_token = json.load(f).get("refresh_token", "")
        except (OSError, ValueError):
            pass

    def _save_state(self) -> None:
        """Keep the (rotating) refresh token so an enrolled machine survives restarts."""
        if "NETLOOM_ENROLL_KEY" not in os.environ and not os.path.exists(self.state_path):
            return
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".", mode=0o700, exist_ok=True)
            tmp = self.state_path + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"refresh_token": self.refresh_token}, f)
            os.replace(tmp, self.state_path)
        except OSError as e:
            log(f"could not save session to {self.state_path}: {e}")

    def _take(self, r: dict) -> None:
        self.token = r["access_token"]
        self.refresh_token = r.get("refresh_token", "")
        self._save_state()

    def login(self) -> None:
        """Start a session: saved session first, then the enrollment key, then a password."""
        if self.refresh_token:
            try:
                self._take(self.call("POST", "/refresh", {"refresh_token": self.refresh_token}, auth=False))
                return
            except ApiError as e:
                if e.code != 401:
                    raise
                self.refresh_token = ""
        if "NETLOOM_USER" in os.environ:
            self._take(self.call("POST", "/login", self._with_key({
                "username": os.environ["NETLOOM_USER"], "password": os.environ["NETLOOM_PASSWORD"], "os": PLATFORM,
            }), auth=False))
            return
        key = os.environ.get("NETLOOM_ENROLL_KEY", "")
        if not key:
            raise ApiError(401, "session expired and no NETLOOM_USER or NETLOOM_ENROLL_KEY to start a new one")
        self._take(self.call("POST", "/enroll", self._with_key(
            {"key": key, "hostname": hostname(), "os": PLATFORM}), auth=False))

    def _with_key(self, body: dict) -> dict:
        if self.public_key:
            body["public_key"] = self.public_key
        return body

    def renew(self) -> None:
        """Refresh the session; log in again only if the refresh token is gone."""
        if self.refresh_token:
            try:
                self._take(self.call("POST", "/refresh", {"refresh_token": self.refresh_token}, auth=False))
                return
            except ApiError as e:
                if e.code != 401:
                    raise
                self.refresh_token = ""
        self.login()

    def authed(self, method: str, path: str, body: dict | None = None):
        """A call that renews the session once on 401."""
        try:
            return self.call(method, path, body)
        except ApiError as e:
            if e.code != 401:
                raise
        self.renew()
        return self.call(method, path, body)


def login_until_ok(api: Api, sleep=time.sleep) -> None:
    while True:
        try:
            api.login()
            return
        except PinMismatch:
            raise
        except ApiError as e:
            # 409: the server still sees this user's previous session as active (single-session rule).
            wait = 30 if e.code == 409 else 10
            log(f"login rejected ({e.code}), retrying in {wait}s")
        except OSError as e:
            wait = 10
            log(f"server unreachable ({e}), retrying in {wait}s")
        sleep(wait)


def local_endpoints() -> list[str]:
    out = []
    for family, flag in (("inet", "-4"), ("inet6", "-6")):
        for link in json.loads(sh("ip", "-j", flag, "addr", "show") or "[]"):
            if link["ifname"] in ("lo", IFACE) or link["ifname"].startswith("wg"):
                continue
            for a in link.get("addr_info", []):
                if a.get("family") != family or a.get("scope") not in (None, "global"):
                    continue
                host = a["local"] if family == "inet" else f"[{a['local']}]"
                out.append(f"{host}:{PORT}")
    return out


def routing_plan(allowed: list[str]) -> list[tuple[str, ...]]:
    """Commands that route `allowed` through the tunnel.

    A default route (full tunnel) is never put in the main table: the tunnel's own UDP
    packets would loop into it. Like wg-quick, the hub tunnel marks its packets and a
    policy rule sends everything else to a table whose default route is the tunnel.
    """
    cmds: list[tuple[str, ...]] = []
    defaults = [c for c in allowed if c in DEFAULTS]
    for cidr in allowed:
        if cidr not in DEFAULTS:
            cmds.append(("ip", "route", "replace", cidr, "dev", IFACE))
    if defaults:
        cmds.append(("wg", "set", IFACE, "fwmark", str(FWMARK)))
        for cidr in defaults:
            fam = "-6" if ":" in cidr else "-4"
            cmds += [
                ("ip", fam, "route", "replace", "default", "dev", IFACE, "table", str(FULL_TABLE)),
                ("ip", fam, "rule", "add", "not", "fwmark", str(FWMARK), "table", str(FULL_TABLE)),
                ("ip", fam, "rule", "add", "table", "main", "suppress_prefixlength", "0"),
            ]
    return cmds


def teardown_plan() -> list[tuple[str, ...]]:
    cmds: list[tuple[str, ...]] = []
    for fam in ("-4", "-6"):
        cmds += [
            ("ip", fam, "rule", "del", "not", "fwmark", str(FWMARK), "table", str(FULL_TABLE)),
            ("ip", fam, "rule", "del", "table", "main", "suppress_prefixlength", "0"),
            ("ip", fam, "route", "flush", "table", str(FULL_TABLE)),
        ]
    cmds.append(("ip", "link", "del", IFACE))
    return cmds


def teardown() -> None:
    for cmd in teardown_plan():
        sh(*cmd, check=False)


def hub_signature(cfg: dict) -> tuple:
    """What forces rebuilding the interface (key, address, hub) vs. just re-routing."""
    srv = cfg["server"]
    return (cfg["peer"]["private_key"], cfg["peer"]["address"], srv["public_key"], srv["endpoint"], srv["listen_port"])


def setup_interface(cfg: dict) -> None:
    teardown()
    sh("ip", "link", "add", IFACE, "type", "wireguard")
    sh("wg", "set", IFACE, "listen-port", str(PORT), "private-key", "/dev/stdin", input=cfg["peer"]["private_key"])
    srv = cfg["server"]
    sh("wg", "set", IFACE, "peer", srv["public_key"], "endpoint", f"{srv['endpoint']}:{srv['listen_port']}",
       "allowed-ips", ",".join(cfg["interface"]["allowed_ips"]), "persistent-keepalive", "25")
    sh("ip", "addr", "add", cfg["peer"]["address"], "dev", IFACE)
    sh("ip", "link", "set", IFACE, "up")
    for cmd in routing_plan(cfg["interface"]["allowed_ips"]):
        sh(*cmd, check=False)
    log(f"hub tunnel up: {cfg['peer']['address']} via {srv['endpoint']}:{srv['listen_port']}")


def update_routes(old: dict, new: dict) -> None:
    """Same key and hub, different AllowedIPs: update the hub peer and the routes in place."""
    srv = new["server"]
    allowed = new["interface"]["allowed_ips"]
    sh("wg", "set", IFACE, "peer", srv["public_key"], "allowed-ips", ",".join(allowed))
    gone = set(old["interface"]["allowed_ips"]) - set(allowed)
    if gone & DEFAULTS:
        teardown_full = [c for c in teardown_plan() if "link" not in c]
        for cmd in teardown_full:
            sh(*cmd, check=False)
    for cidr in gone - DEFAULTS:
        sh("ip", "route", "del", cidr, "dev", IFACE, check=False)
    for cmd in routing_plan(allowed):
        sh(*cmd, check=False)
    log(f"routes updated: {len(allowed)} destinations")


def apply_config(old: dict | None, new: dict) -> None:
    if old is None or hub_signature(old) != hub_signature(new):
        setup_interface(new)
    elif old["interface"]["allowed_ips"] != new["interface"]["allowed_ips"]:
        update_routes(old, new)


def handshakes() -> dict[str, int]:
    out = {}
    for line in sh("wg", "show", IFACE, "latest-handshakes").splitlines():
        k, _, t = line.partition("\t")
        out[k] = int(t or 0)
    return out


NFT_TABLE = "netloom"


def firewall_script(peers: list[dict], iface: str = None) -> str:
    """nftables ruleset enforcing each mesh peer's `inbound` on the tunnel interface.

    Traffic from addresses that are not direct mesh peers came through the hub and was
    filtered there, so it is left alone. Values are validated: nothing from the server is
    pasted into the script unchecked.
    """
    iface = iface or IFACE
    lines = [f'    iifname "{iface}" ct state established,related accept']
    for p in sorted(peers, key=lambda x: x["tunnel_ip"]):
        ip = ipaddress.ip_address(p["tunnel_ip"])
        fam = "ip6" if ip.version == 6 else "ip"
        src = f'iifname "{iface}" {fam} saddr {ip}'
        rule = p.get("inbound") or {"all": True, "rules": []}
        if rule.get("all"):
            lines.append(f"    {src} accept")
            continue
        for r in rule.get("rules", []):
            proto = r["protocol"]
            a, b = int(r["port_start"]), int(r["port_end"])
            if proto not in ("tcp", "udp") or not (1 <= a <= b <= 65535):
                continue
            ports = str(a) if a == b else f"{a}-{b}"
            lines.append(f"    {src} {proto} dport {ports} accept")
        lines.append(f"    {src} drop")
    body = "\n".join(lines)
    return (
        f"table inet {NFT_TABLE} {{}}\n"
        f"delete table inet {NFT_TABLE}\n"
        f"table inet {NFT_TABLE} {{\n"
        f"  chain input {{\n"
        f"    type filter hook input priority filter; policy accept;\n"
        f"{body}\n"
        f"  }}\n"
        f"}}\n"
    )


class LocalFirewall:
    """Applies firewall_script() atomically with `nft -f -`, only when it changes."""

    def __init__(self) -> None:
        self.enabled = os.environ.get("NETLOOM_LOCAL_FIREWALL") != "0" and shutil.which("nft") is not None
        self.applied = ""

    def apply(self, peers: list[dict]) -> None:
        if not self.enabled:
            return
        script = firewall_script(peers)
        if script == self.applied:
            return
        try:
            sh("nft", "-f", "-", input=script)
            self.applied = script
        except RuntimeError as e:
            # Fail closed for the mesh: stop claiming we filter, so the server only offers fully-open pairs.
            log(f"local firewall could not be applied ({e}); disabling it")
            self.enabled = False

    def teardown(self) -> None:
        if self.applied:
            sh("nft", "delete", "table", "inet", NFT_TABLE, check=False)
            self.applied = ""


EXIT_TABLE = "netloom_exit"


def exit_script(iface: str = None) -> str:
    """nftables: masquerade what arrives from the tunnel and leaves by any other interface."""
    iface = iface or IFACE
    return "\n".join([
        f"table ip {EXIT_TABLE} {{",
        "  chain post {",
        "    type nat hook postrouting priority srcnat; policy accept;",
        f'    iifname "{iface}" oifname != "{iface}" masquerade',
        "  }",
        "}",
    ]) + "\n"


class ExitNode:
    """This device is the internet gateway: forward and masquerade full-tunnel traffic."""

    def __init__(self) -> None:
        self.on = False

    def set(self, wanted: bool) -> None:
        if wanted == self.on:
            return
        if wanted:
            sh("sysctl", "-qw", "net.ipv4.ip_forward=1", check=False)
            sh("nft", "delete", "table", "ip", EXIT_TABLE, check=False)
            try:
                sh("nft", "-f", "-", input=exit_script())
            except Exception as e:  # noqa: BLE001
                log(f"exit node: nft failed ({e}); traffic through this device will not reach the internet")
                return
            log("exit node on: forwarding VPN traffic to the internet")
        else:
            sh("nft", "delete", "table", "ip", EXIT_TABLE, check=False)
            log("exit node off")
        self.on = wanted


def set_dns(cfg: dict) -> None:
    """Split DNS with systemd-resolved: only names in the VPN domain go to the hub."""
    domain = (cfg.get("metadata") or {}).get("dns_domain")
    servers = [d.strip() for d in ((cfg.get("interface") or {}).get("dns") or "").split(",")]
    servers = [d for d in servers if d and _is_ip(d)]
    if not domain or not servers or not shutil.which("resolvectl"):
        return
    sh("resolvectl", "dns", IFACE, *servers, check=False)
    sh("resolvectl", "domain", IFACE, f"~{domain}", check=False)


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


class Mesh:
    """Per-peer state machine: trying endpoint i -> direct, or fallen back to the hub."""

    def __init__(self) -> None:
        self.state: dict[int, dict] = {}

    def _add(self, p: dict, ep: str) -> None:
        """Probe a direct path. No AllowedIPs yet: traffic keeps flowing through the hub meanwhile;
        the keepalive alone makes WireGuard attempt the handshake."""
        sh("wg", "set", IFACE, "peer", p["public_key"], "endpoint", ep, "allowed-ips", "",
           "persistent-keepalive", str(p["persistent_keepalive"]))

    def _route(self, p: dict, on: bool) -> None:
        sh("wg", "set", IFACE, "peer", p["public_key"], "allowed-ips", f"{p['tunnel_ip']}/32" if on else "")

    def _remove(self, p: dict) -> None:
        sh("wg", "set", IFACE, "peer", p["public_key"], "remove", check=False)

    def clear(self) -> None:
        for st in self.state.values():
            self._remove(st["peer"])
        self.state.clear()

    def reconcile(self, desired: list[dict]) -> tuple[list[int], list[int]]:
        now = time.time()
        hs = handshakes()
        wanted = {p["peer_id"]: p for p in desired}
        for pid in list(self.state):
            if pid not in wanted:
                self._remove(self.state[pid]["peer"])
                del self.state[pid]
                log(f"mesh: {pid} no longer allowed, removed")
        direct, relayed = [], []
        for pid, p in wanted.items():
            st = self.state.get(pid)
            if st is not None and st["peer"]["public_key"] != p["public_key"]:
                self._remove(st["peer"])  # the device got a new key: drop the old WireGuard peer
                log(f"mesh: {p['name']} changed its key")
                st = None
            if st is None or (st["mode"] == "relayed" and now >= st["retry_at"]):
                st = {"peer": p, "mode": "trying", "idx": 0, "since": now, "retry_at": 0}
                self.state[pid] = st
                self._add(p, p["endpoints"][0])
                log(f"mesh: trying {p['name']} at {p['endpoints'][0]}")
            st["peer"] = p
            fresh = now - hs.get(p["public_key"], 0) < HANDSHAKE_FRESH
            if st["mode"] in ("trying", "direct") and fresh and hs.get(p["public_key"], 0) > 0:
                if st["mode"] != "direct":
                    self._route(p, True)
                    log(f"mesh: DIRECT with {p['name']}")
                st["mode"] = "direct"
                direct.append(pid)
            elif st["mode"] == "direct":  # lost it: give the traffic back to the hub, probe again
                st.update(mode="trying", idx=0, since=now)
                self._add(p, p["endpoints"][0])
                log(f"mesh: lost direct path to {p['name']}, back to the hub while probing")
            elif st["mode"] == "trying" and now - st["since"] > DIRECT_TIMEOUT:
                st["idx"] += 1
                if st["idx"] < len(p["endpoints"]):
                    st["since"] = now
                    self._add(p, p["endpoints"][st["idx"]])
                    log(f"mesh: trying {p['name']} at {p['endpoints'][st['idx']]}")
                else:
                    self._remove(p)
                    st.update(mode="relayed", retry_at=now + BACKOFF)
                    log(f"mesh: no direct path to {p['name']}, using the hub (retry in {BACKOFF}s)")
            if st["mode"] == "relayed":
                relayed.append(pid)
        return direct, relayed


class KeyStore:
    """The device's WireGuard key pair. The private half never leaves this file."""

    def __init__(self, path: str = KEY_PATH, wg: str = "wg") -> None:
        self.path = path
        self.wg = wg  # wg.exe's full path on Windows, Homebrew's wg on macOS
        self.private = ""
        self.public = ""

    def _write(self, path: str, private: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(private + "\n")

    def generate(self) -> tuple[str, str]:
        private = sh(self.wg, "genkey").strip()
        return private, sh(self.wg, "pubkey", input=private).strip()

    def load_or_create(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                self.private = f.read().strip()
        except OSError:
            self.private = ""
        if self.private:
            self.public = sh(self.wg, "pubkey", input=self.private).strip()
            return
        self.private, self.public = self.generate()
        self._write(self.path, self.private)
        log(f"generated a new WireGuard key in {self.path}")

    def age_days(self, now: float | None = None) -> float:
        try:
            return ((now or time.time()) - os.stat(self.path).st_mtime) / 86400
        except OSError:
            return 0.0

    def rotate(self, api: "Api") -> bool:
        """New pair → tell the server → only then replace the file. On failure the old key stays."""
        private, public = self.generate()
        tmp = self.path + ".new"
        self._write(tmp, private)
        try:
            api.authed("POST", "/rotate-key", {"public_key": public})
        except (ApiError, OSError) as e:
            os.unlink(tmp)
            log(f"key rotation refused ({e}); keeping the current key")
            return False
        os.replace(tmp, self.path)
        self.private, self.public = private, public
        api.public_key = public
        log("WireGuard key rotated")
        return True


# ── Platforms ───────────────────────────────────────────────────────────────────
# Linux drives the kernel directly (ip, wg, nft) and supports everything. Windows and macOS
# are "hub only": one tunnel to the hub through the official WireGuard tooling, no mesh,
# relay, local firewall or exit node.

class LinuxPlatform:
    name = "linux"
    hub_only = False
    wg = "wg"

    # Looked up at call time so the module-level functions stay the single source of truth.
    def apply_config(self, old: dict | None, new: dict) -> None:
        apply_config(old, new)

    def handshakes(self) -> dict[str, int]:
        return handshakes()

    def set_dns(self, cfg: dict) -> None:
        set_dns(cfg)

    def teardown(self) -> None:
        teardown()


B64_KEY = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw480]=$")
HOST = re.compile(r"^[A-Za-z0-9.\-]{1,253}$|^\[?[0-9A-Fa-f:.]+\]?$")
TUNNEL = "netloom"


def _key(value: str, what: str) -> str:
    if not isinstance(value, str) or not B64_KEY.match(value):
        raise ValueError(f"invalid {what}")
    return value


def render_wg_conf(cfg: dict) -> str:
    """wg-quick style config for the hub tunnel. Every value from the server is validated, so
    nothing can add a line (PostUp = ... would run as SYSTEM/root)."""
    peer, srv, iface = cfg["peer"], cfg["server"], cfg.get("interface") or {}
    address = str(ipaddress.ip_interface(peer["address"]))
    allowed = [str(ipaddress.ip_network(c, strict=False)) for c in iface.get("allowed_ips") or []]
    host = str(srv["endpoint"])
    if not HOST.match(host):
        raise ValueError("invalid hub endpoint")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = int(srv["listen_port"])
    if not 1 <= port <= 65535:
        raise ValueError("invalid hub port")
    dns = [d.strip() for d in (iface.get("dns") or "").split(",")]
    dns = [d for d in dns if d and _is_ip(d)]
    lines = [
        "[Interface]",
        f"PrivateKey = {_key(peer['private_key'], 'private key')}",
        f"Address = {address}",
    ]
    if dns:
        lines.append(f"DNS = {', '.join(dns)}")
    lines += [
        "",
        "[Peer]",
        f"PublicKey = {_key(srv['public_key'], 'hub public key')}",
        f"Endpoint = {host}:{port}",
        f"AllowedIPs = {', '.join(allowed)}",
        "PersistentKeepalive = 25",
    ]
    return "\n".join(lines) + "\n"


def parse_handshakes(out: str) -> dict[str, int]:
    hs = {}
    for line in out.splitlines():
        k, _, t = line.partition("\t")
        if k:
            try:
                hs[k] = int(t or 0)
            except ValueError:
                continue
    return hs


class HubOnlyPlatform:
    """Shared by Windows and macOS: render netloom.conf, (re)start the tunnel when it changes."""
    name = "hub-only"
    hub_only = True
    conf_path = ""
    wg = "wg"

    def __init__(self, run=None, sleep=time.sleep) -> None:
        self._run = run
        self.sleep = sleep
        self.applied = ""

    def run(self, *args: str, input: str | None = None, check: bool = True) -> str:
        return (self._run or sh)(*args, input=input, check=check)

    def write_conf(self, text: str) -> None:
        folder = os.path.dirname(self.conf_path) if self.name != "windows" else ntpath.dirname(self.conf_path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        tmp = self.conf_path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, self.conf_path)
        self.restrict(self.conf_path)

    def restrict(self, path: str) -> None:
        pass

    def remove_conf(self) -> None:
        try:
            os.unlink(self.conf_path)
        except OSError:
            pass

    def apply_config(self, old: dict | None, new: dict) -> None:
        text = render_wg_conf(new)
        if old is not None and text == self.applied:
            return
        self.write_conf(text)
        self.restart(first=old is None)
        self.applied = text
        log(f"hub tunnel up: {new['peer']['address']} via {new['server']['endpoint']}:{new['server']['listen_port']}")

    def restart(self, first: bool) -> None:
        raise NotImplementedError

    def set_dns(self, cfg: dict) -> None:
        pass  # DNS goes in netloom.conf

    def iface(self) -> str | None:
        return TUNNEL

    def handshakes(self) -> dict[str, int]:
        name = self.iface()
        if not name:
            return {}
        try:
            return parse_handshakes(self.run(self.wg, "show", name, "latest-handshakes"))
        except RuntimeError:
            return {}


class WindowsPlatform(HubOnlyPlatform):
    """Official WireGuard for Windows: the tunnel is a service named WireGuardTunnel$netloom."""
    name = "windows"

    def __init__(self, env=None, run=None, sleep=time.sleep) -> None:
        super().__init__(run, sleep)
        env = os.environ if env is None else env
        wg_dir = env.get("NETLOOM_WG_DIR") or ntpath.join(env.get("ProgramFiles") or r"C:\Program Files", "WireGuard")
        self.wireguard = ntpath.join(wg_dir, "wireguard.exe")
        self.wg = ntpath.join(wg_dir, "wg.exe")
        self.conf_path = ntpath.join(state_dir("windows", env), f"{TUNNEL}.conf")

    def restrict(self, path: str) -> None:
        # Only SYSTEM (S-1-5-18) and Administrators (S-1-5-32-544): the file holds the private key.
        self.run("icacls", path, "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F", check=False)

    def restart(self, first: bool) -> None:
        """Uninstall + install: routes and DNS are only set when the tunnel service starts."""
        self.run(self.wireguard, "/uninstalltunnelservice", TUNNEL, check=False)
        for attempt in range(5):
            try:
                self.run(self.wireguard, "/installtunnelservice", self.conf_path)
                return
            except RuntimeError as e:  # the old service may still be marked for deletion
                if attempt == 4:
                    raise
                log(f"installing the tunnel service failed ({e}), retrying")
                self.sleep(2)

    def teardown(self) -> None:
        self.run(self.wireguard, "/uninstalltunnelservice", TUNNEL, check=False)
        self.remove_conf()
        self.applied = ""


class MacPlatform(HubOnlyPlatform):
    """Homebrew's wireguard-tools: wg-quick up/down on a utun interface."""
    name = "macos"
    NAME_FILE = f"/var/run/wireguard/{TUNNEL}.name"

    def __init__(self, env=None, run=None, sleep=time.sleep, isdir=os.path.isdir, which=shutil.which) -> None:
        super().__init__(run, sleep)
        env = os.environ if env is None else env
        prefix = "/opt/homebrew" if isdir("/opt/homebrew") else "/usr/local"  # Apple Silicon vs Intel
        conf_dir = env.get("NETLOOM_WG_CONF_DIR") or f"{prefix}/etc/wireguard"
        self.conf_path = f"{conf_dir}/{TUNNEL}.conf"
        self.wg = which("wg") or f"{prefix}/bin/wg"
        self.wg_quick = which("wg-quick") or f"{prefix}/bin/wg-quick"

    def restart(self, first: bool) -> None:
        self.run(self.wg_quick, "down", self.conf_path, check=False)
        self.run(self.wg_quick, "up", self.conf_path)

    def iface(self) -> str | None:
        try:
            with open(self.NAME_FILE, encoding="utf-8") as f:
                name = f.read().strip()
        except OSError:
            return None
        return name if re.fullmatch(r"utun\d+", name) else None

    def teardown(self) -> None:
        self.run(self.wg_quick, "down", self.conf_path, check=False)
        self.applied = ""


def current_platform(name: str | None = None):
    name = name or platform_name()
    if name == "windows":
        return WindowsPlatform()
    if name == "macos":
        return MacPlatform()
    return LinuxPlatform()


class Agent:
    def __init__(self, api: Api, keys: "KeyStore | None" = None, platform=None) -> None:
        self.api = api
        self.keys = keys
        self.platform = platform or current_platform()
        self.cfg: dict | None = None
        self.mesh = Mesh()
        self.firewall = LocalFirewall()
        self.stopping = False
        self.nat = "unknown"
        self.nat_checked = 0.0
        self.relay: Relay | None = None
        self.exit = ExitNode()
        self.hub_since = time.time()  # when we last saw (or started waiting for) a hub handshake

    def sync_config(self) -> None:
        """Fetch /config on start and whenever the server publishes a new revision."""
        if self.cfg is not None:
            version = self.api.authed("GET", "/config/version")
            if version["current_revision"] == self.cfg["revision"]:
                return
        new = self.api.authed("GET", "/config")
        if not new["peer"].get("private_key"):
            if not self.keys or not self.keys.private:
                raise ApiError(409, "the server expects this device to hold its own key, but there is none")
            new["peer"]["private_key"] = self.keys.private
        if self.cfg is not None and hub_signature(self.cfg) != hub_signature(new):
            self.mesh.clear()  # a new key or hub: mesh peers are set up again on the new interface
        if self.cfg is None or hub_signature(self.cfg) != hub_signature(new):
            self.close_relay()  # a fresh interface points at the real hub endpoint again
            self.hub_since = time.time()
        self.platform.apply_config(self.cfg, new)
        self.cfg = new
        exit_node = bool((new.get("metadata") or {}).get("exit_node"))
        if self.platform.hub_only:
            if exit_node:
                log(f"exit node is not supported on {self.platform.name}; ignoring it")
        else:
            self.exit.set(exit_node)
        self.platform.set_dns(new)
        log(f"config revision {new['revision']} applied")

    def maybe_rotate(self, now: float | None = None) -> None:
        if not self.keys or ROTATE_DAYS <= 0 or self.keys.age_days(now) < ROTATE_DAYS:
            return
        if self.keys.rotate(self.api):
            self.mesh.clear()
            self.cfg = None  # rebuild the tunnel with the new key on the next sync

    def hub_endpoint(self, endpoint: str) -> None:
        assert self.cfg is not None
        sh("wg", "set", IFACE, "peer", self.cfg["server"]["public_key"], "endpoint", endpoint, check=False)

    def close_relay(self) -> None:
        if self.relay:
            self.relay.close()
            self.relay = None
            log("relay closed")

    def check_hub_path(self, now: float | None = None) -> None:
        """Fall back to the TLS relay when the hub hasn't answered over UDP; retry UDP now and then."""
        assert self.cfg is not None
        now = now if now is not None else time.time()
        srv = self.cfg.get("server")
        if not srv:
            return
        last = handshakes().get(srv["public_key"], 0)
        if last and now - last < HANDSHAKE_FRESH:
            self.hub_since = now
            return
        if now - self.hub_since < RELAY_AFTER:
            return
        self.hub_since = now
        if self.relay:  # relay up but still no handshake: try plain UDP again
            self.close_relay()
            self.hub_endpoint(f"{srv['endpoint']}:{srv['listen_port']}")
            return
        nat = self.nat_settings()
        port = nat.get("relay_port")
        if port and os.environ.get("NETLOOM_RELAY") != "0":
            log("no hub handshake over UDP: switching to the TLS relay")
            # Hubs that route per device (multi-network) learn which one this is.
            peer_id = (self.cfg.get("metadata") or {}).get("peer_id") if nat.get("relay_peer") else None
            self.relay = Relay(self.api, port, peer_id) if peer_id else Relay(self.api, port)
            self.hub_endpoint(f"{RELAY_LOCAL[0]}:{RELAY_LOCAL[1]}")

    def nat_settings(self) -> dict:
        try:
            return self.api.authed("GET", "/settings") or {}
        except Exception:  # noqa: BLE001 — NAT helpers are optional
            return {}

    def check_nat(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        if now - self.nat_checked < NAT_EVERY:
            return
        self.nat_checked = now
        host = getattr(self.api, "host", "")
        self.nat = nat_type(host, self.nat_settings().get("stun_port")) if host else "unknown"
        log(f"NAT type: {self.nat}")

    def tick(self) -> None:
        self.maybe_rotate()
        self.sync_config()
        assert self.cfg is not None
        if self.platform.hub_only:
            self.tick_hub_only()
            return
        self.check_hub_path()
        self.check_nat()
        peer_id = self.cfg["metadata"]["peer_id"]
        self.api.authed("POST", "/status", {"peer_id": peer_id, "applied_revision": self.cfg["revision"],
                                            "tunnel_status": "connected"})
        self.api.authed("POST", "/mesh/candidates", {"peer_id": peer_id, "listen_port": PORT,
                                                      "local_endpoints": local_endpoints(),
                                                      "firewall": self.firewall.enabled,
                                                      # Behind the relay no direct UDP link can work.
                                                      "nat_type": "blocked" if self.relay else self.nat})
        m = self.api.authed("GET", f"/mesh?peer_id={peer_id}")
        offered = m["peers"] if m["enabled"] else []
        # Rules first, then links: a direct path never exists without its filter.
        self.firewall.apply(offered)
        if offered and not self.firewall.enabled and any(not (p.get("inbound") or {}).get("all", True) for p in offered):
            offered = [p for p in offered if (p.get("inbound") or {}).get("all", True)]
        direct, relayed = self.mesh.reconcile(offered)
        self.api.authed("POST", "/mesh/status", {"peer_id": peer_id, "direct": direct, "relayed": relayed})

    def tick_hub_only(self, now: float | None = None) -> None:
        """Windows/macOS: report the hub tunnel only. No /mesh calls: a device that never reports
        candidates is never offered to other devices for direct links."""
        assert self.cfg is not None
        now = now if now is not None else time.time()
        last = self.platform.handshakes().get(self.cfg["server"]["public_key"], 0)
        body = {"peer_id": self.cfg["metadata"]["peer_id"], "applied_revision": self.cfg["revision"],
                "tunnel_status": "connected" if last and now - last < HANDSHAKE_FRESH else "connecting"}
        if last:
            body["last_handshake"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(last))
        self.api.authed("POST", "/status", body)

    def stop(self, *_args) -> None:
        self.stopping = True

    def shutdown(self) -> None:
        log("stopping: closing the session and removing the tunnel")
        try:
            self.api.authed("POST", "/disconnect")
        except Exception as e:  # noqa: BLE001 — best effort on the way out
            log(f"disconnect failed: {e}")
        if self.platform.hub_only:
            self.platform.teardown()
            return
        self.mesh.clear()
        self.firewall.teardown()
        self.close_relay()
        self.exit.set(False)
        self.platform.teardown()

    def run(self, sleep=time.sleep) -> None:
        login_until_ok(self.api, sleep)
        while not self.stopping:
            try:
                self.tick()
            except PinMismatch:
                raise
            except ApiError as e:
                if e.code in (401, 409):  # session lost and refresh refused: start over
                    login_until_ok(self.api, sleep)
                else:
                    log(f"server error {e}")
            except Exception as e:  # noqa: BLE001 — keep the tunnel up whatever happens
                log(f"error: {e}")
            if not self.stopping:
                sleep(TICK)
        self.shutdown()


def main() -> int:
    has_identity = "NETLOOM_USER" in os.environ or "NETLOOM_ENROLL_KEY" in os.environ or os.path.exists(STATE_PATH)
    if not BASE.startswith("http") or not has_identity:
        print(__doc__)
        return 2
    api = Api()
    platform = current_platform()
    keys = None
    if os.environ.get("NETLOOM_SERVER_KEYS") != "1":
        keys = KeyStore(wg=platform.wg)
        keys.load_or_create()
        api.public_key = keys.public
    agent = Agent(api, keys, platform)
    log(f"NetLoom agent {VERSION} on {platform.name}" + (" (hub only)" if platform.hub_only else ""))
    signal.signal(signal.SIGTERM, agent.stop)
    signal.signal(signal.SIGINT, agent.stop)
    try:
        agent.run()
    except PinMismatch as e:
        log(f"refusing to talk to the server: {e}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
