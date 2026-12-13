#!/usr/bin/env python3
"""NetLoom mesh agent — reference implementation for Linux (MVP).

Connects the device to the NetLoom hub and, when the server enables mesh, sets up direct
WireGuard links to the devices it is allowed to reach. If a direct link gets no handshake,
it is removed and traffic keeps going through the hub. Contract: docs/superpowers/specs/
2026-12-01-mesh-design.md. Needs root, `wg` and `ip`. Standard library only.

Environment:
  NETLOOM_URL         https://server:7772              (client API)
  NETLOOM_USER / NETLOOM_PASSWORD                       device owner's credentials, or
  NETLOOM_ENROLL_KEY  enrollment key (nlek_...) for unattended machines: used once to join,
                      then the session lives in NETLOOM_STATE and renews itself.
  NETLOOM_STATE       session file (default /var/lib/netloom/agent.json, mode 0600)
  NETLOOM_KEY_FILE    WireGuard private key generated here (default: private.key next to NETLOOM_STATE,
                      mode 0600). Only the public key is sent; the server never sees the private one.
  NETLOOM_KEY_ROTATE_DAYS  rotate that key every N days (default 30, 0 = never)
  NETLOOM_SERVER_KEYS=1    legacy: let the server generate the key pair instead
  NETLOOM_CERT_SHA256 optional SHA-256 fingerprint of the server certificate (pinning).
                      Checked right after the TLS handshake, before anything is sent.
  NETLOOM_INSECURE=1  skip TLS verification (lab only)
  NETLOOM_IFACE       wg interface name (default wg-netloom)
  NETLOOM_LISTEN_PORT local WireGuard port (default 51821)
  NETLOOM_LOCAL_FIREWALL=0  do not filter inbound mesh traffic with nftables (then the server
                      only offers direct links that are open on every port in both directions)
"""
from __future__ import annotations

import hashlib
import ipaddress
import shutil
import http.client
import json
import os
import signal
import ssl
import subprocess
import sys
import time
import urllib.parse

BASE = os.environ.get("NETLOOM_URL", "").rstrip("/")
URL = BASE + "/api/v1/client"
IFACE = os.environ.get("NETLOOM_IFACE", "wg-netloom")
PORT = int(os.environ.get("NETLOOM_LISTEN_PORT", "51821"))
TICK = 10
STATE_PATH = os.environ.get("NETLOOM_STATE", "/var/lib/netloom/agent.json")
KEY_PATH = os.environ.get("NETLOOM_KEY_FILE", os.path.join(os.path.dirname(STATE_PATH) or ".", "private.key"))
ROTATE_DAYS = float(os.environ.get("NETLOOM_KEY_ROTATE_DAYS", "30"))
DIRECT_TIMEOUT = 20      # seconds without handshake before trying the next endpoint
BACKOFF = 60             # seconds before retrying a peer that fell back to the hub
HANDSHAKE_FRESH = 180
FWMARK = 51820           # full tunnel: the hub tunnel's own packets carry this mark
FULL_TABLE = 51820       # routing table holding the default route through the tunnel
DEFAULTS = {"0.0.0.0/0", "::/0"}
VERSION = "0.2"


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def sh(*args: str, input: str | None = None, check: bool = True) -> str:
    r = subprocess.run(list(args), input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


class ApiError(Exception):
    def __init__(self, code: int, detail: str = "") -> None:
        super().__init__(f"HTTP {code} {detail}".strip())
        self.code = code


class PinMismatch(Exception):
    pass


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
            headers = {"Content-Type": "application/json", "User-Agent": f"NetLoomMeshAgent/{VERSION} (Linux)"}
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
                "username": os.environ["NETLOOM_USER"], "password": os.environ["NETLOOM_PASSWORD"], "os": "linux",
            }), auth=False))
            return
        key = os.environ.get("NETLOOM_ENROLL_KEY", "")
        if not key:
            raise ApiError(401, "session expired and no NETLOOM_USER or NETLOOM_ENROLL_KEY to start a new one")
        self._take(self.call("POST", "/enroll", self._with_key(
            {"key": key, "hostname": os.uname().nodename, "os": "linux"}), auth=False))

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

    def __init__(self, path: str = KEY_PATH) -> None:
        self.path = path
        self.private = ""
        self.public = ""

    def _write(self, path: str, private: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(private + "\n")

    @staticmethod
    def generate() -> tuple[str, str]:
        private = sh("wg", "genkey").strip()
        return private, sh("wg", "pubkey", input=private).strip()

    def load_or_create(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                self.private = f.read().strip()
        except OSError:
            self.private = ""
        if self.private:
            self.public = sh("wg", "pubkey", input=self.private).strip()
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


class Agent:
    def __init__(self, api: Api, keys: "KeyStore | None" = None) -> None:
        self.api = api
        self.keys = keys
        self.cfg: dict | None = None
        self.mesh = Mesh()
        self.firewall = LocalFirewall()
        self.stopping = False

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
        apply_config(self.cfg, new)
        self.cfg = new
        log(f"config revision {new['revision']} applied")

    def maybe_rotate(self, now: float | None = None) -> None:
        if not self.keys or ROTATE_DAYS <= 0 or self.keys.age_days(now) < ROTATE_DAYS:
            return
        if self.keys.rotate(self.api):
            self.mesh.clear()
            self.cfg = None  # rebuild the tunnel with the new key on the next sync

    def tick(self) -> None:
        self.maybe_rotate()
        self.sync_config()
        assert self.cfg is not None
        peer_id = self.cfg["metadata"]["peer_id"]
        self.api.authed("POST", "/status", {"peer_id": peer_id, "applied_revision": self.cfg["revision"],
                                            "tunnel_status": "connected"})
        self.api.authed("POST", "/mesh/candidates", {"peer_id": peer_id, "listen_port": PORT,
                                                      "local_endpoints": local_endpoints(),
                                                      "firewall": self.firewall.enabled})
        m = self.api.authed("GET", f"/mesh?peer_id={peer_id}")
        offered = m["peers"] if m["enabled"] else []
        # Rules first, then links: a direct path never exists without its filter.
        self.firewall.apply(offered)
        if offered and not self.firewall.enabled and any(not (p.get("inbound") or {}).get("all", True) for p in offered):
            offered = [p for p in offered if (p.get("inbound") or {}).get("all", True)]
        direct, relayed = self.mesh.reconcile(offered)
        self.api.authed("POST", "/mesh/status", {"peer_id": peer_id, "direct": direct, "relayed": relayed})

    def stop(self, *_args) -> None:
        self.stopping = True

    def shutdown(self) -> None:
        log("stopping: closing the session and removing the tunnel")
        try:
            self.api.authed("POST", "/disconnect")
        except Exception as e:  # noqa: BLE001 — best effort on the way out
            log(f"disconnect failed: {e}")
        self.mesh.clear()
        self.firewall.teardown()
        teardown()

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
    keys = None
    if os.environ.get("NETLOOM_SERVER_KEYS") != "1":
        keys = KeyStore()
        keys.load_or_create()
        api.public_key = keys.public
    agent = Agent(api, keys)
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
