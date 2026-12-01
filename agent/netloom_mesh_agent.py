#!/usr/bin/env python3
"""NetLoom mesh agent — reference implementation for Linux (MVP).

Connects the device to the NetLoom hub and, when the server enables mesh, sets up direct
WireGuard links to the devices it is allowed to reach. If a direct link gets no handshake,
it is removed and traffic keeps going through the hub. Contract: docs/superpowers/specs/
2026-12-01-mesh-design.md. Needs root, `wg` and `ip`. Standard library only.

Environment:
  NETLOOM_URL         https://server:7772              (client API)
  NETLOOM_USER / NETLOOM_PASSWORD                       device owner's credentials
  NETLOOM_CERT_SHA256 optional SHA-256 fingerprint of the server certificate (pinning)
  NETLOOM_INSECURE=1  skip TLS verification (lab only)
  NETLOOM_IFACE       wg interface name (default wg-netloom)
  NETLOOM_LISTEN_PORT local WireGuard port (default 51821)
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("NETLOOM_URL", "").rstrip("/") + "/api/v1/client"
IFACE = os.environ.get("NETLOOM_IFACE", "wg-netloom")
PORT = int(os.environ.get("NETLOOM_LISTEN_PORT", "51821"))
TICK = 10
DIRECT_TIMEOUT = 20      # seconds without handshake before trying the next endpoint
BACKOFF = 60             # seconds before retrying a peer that fell back to the hub
HANDSHAKE_FRESH = 180


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def sh(*args: str, input: str | None = None, check: bool = True) -> str:
    r = subprocess.run(list(args), input=input, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


class Api:
    def __init__(self) -> None:
        self.token = ""
        self.ctx = ssl.create_default_context()
        if os.environ.get("NETLOOM_INSECURE") == "1" or os.environ.get("NETLOOM_CERT_SHA256"):
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE
        self.pin = os.environ.get("NETLOOM_CERT_SHA256", "").replace(":", "").lower()

    def _check_pin(self, resp) -> None:
        if not self.pin:
            return
        der = resp.fp.raw._sock.getpeercert(binary_form=True)  # type: ignore[attr-defined]
        if hashlib.sha256(der).hexdigest() != self.pin:
            raise RuntimeError("server certificate fingerprint does not match NETLOOM_CERT_SHA256")

    def call(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(URL + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "NetLoomMeshAgent/0.1 (Linux)")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, context=self.ctx, timeout=15) as resp:
            self._check_pin(resp)
            raw = resp.read()
            return json.loads(raw) if raw else None

    def login(self) -> None:
        r = self.call("POST", "/login", {"username": os.environ["NETLOOM_USER"], "password": os.environ["NETLOOM_PASSWORD"]})
        self.token = r["access_token"]


def local_endpoints() -> list[str]:
    out = []
    for link in json.loads(sh("ip", "-j", "-4", "addr", "show")):
        if link["ifname"] in ("lo", IFACE) or link["ifname"].startswith("wg"):
            continue
        for a in link.get("addr_info", []):
            if a.get("family") == "inet":
                out.append(f"{a['local']}:{PORT}")
    return out


def setup_interface(cfg: dict) -> None:
    sh("ip", "link", "del", IFACE, check=False)
    sh("ip", "link", "add", IFACE, "type", "wireguard")
    key = cfg["peer"]["private_key"]
    sh("wg", "set", IFACE, "listen-port", str(PORT), "private-key", "/dev/stdin", input=key)
    srv = cfg["server"]
    allowed = ",".join(cfg["interface"]["allowed_ips"])
    sh("wg", "set", IFACE, "peer", srv["public_key"], "endpoint", f"{srv['endpoint']}:{srv['listen_port']}",
       "allowed-ips", allowed, "persistent-keepalive", "25")
    sh("ip", "addr", "add", cfg["peer"]["address"], "dev", IFACE)
    sh("ip", "link", "set", IFACE, "up")
    for cidr in cfg["interface"]["allowed_ips"]:
        sh("ip", "route", "replace", cidr, "dev", IFACE, check=False)
    log(f"hub tunnel up: {cfg['peer']['address']} via {srv['endpoint']}:{srv['listen_port']}")


def handshakes() -> dict[str, int]:
    out = {}
    for line in sh("wg", "show", IFACE, "latest-handshakes").splitlines():
        k, _, t = line.partition("\t")
        out[k] = int(t or 0)
    return out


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
            if st is None or (st["mode"] == "relayed" and now >= st["retry_at"]) or st["peer"]["public_key"] != p["public_key"]:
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


def main() -> int:
    if not URL.startswith("http") or "NETLOOM_USER" not in os.environ:
        print(__doc__)
        return 2
    api = Api()
    while True:
        try:
            api.login()
            break
        except urllib.error.HTTPError as e:  # type: ignore[attr-defined]
            # 409: the server still sees this user's previous session as active (single-session rule).
            wait = 30 if e.code == 409 else 10
            log(f"login rejected ({e.code}), retrying in {wait}s")
            time.sleep(wait)
        except OSError as e:
            log(f"server unreachable ({e}), retrying in 10s")
            time.sleep(10)
    cfg = api.call("GET", "/config")
    peer_id = cfg["metadata"]["peer_id"]
    setup_interface(cfg)
    mesh = Mesh()
    while True:
        try:
            api.call("POST", "/status", {"peer_id": peer_id, "applied_revision": cfg["revision"], "tunnel_status": "connected"})
            api.call("POST", "/mesh/candidates", {"peer_id": peer_id, "listen_port": PORT, "local_endpoints": local_endpoints()})
            m = api.call("GET", f"/mesh?peer_id={peer_id}")
            direct, relayed = mesh.reconcile(m["peers"] if m["enabled"] else [])
            api.call("POST", "/mesh/status", {"peer_id": peer_id, "direct": direct, "relayed": relayed})
        except urllib.error.HTTPError as e:  # type: ignore[attr-defined]
            if e.code == 401:
                api.login()
            else:
                log(f"server error {e.code}")
        except Exception as e:  # noqa: BLE001 — keep the tunnel up whatever happens
            log(f"error: {e}")
        time.sleep(TICK)


if __name__ == "__main__":
    sys.exit(main())
