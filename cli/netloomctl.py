#!/usr/bin/env python3
"""netloomctl: command-line client for the NetLoom dashboard API.

Single file, Python 3.9+ standard library only. Authenticates with a personal API
token (Settings > API tokens in the dashboard, or `netloomctl tokens create`).

Configuration (flags override the environment):
  NETLOOM_URL           dashboard URL, e.g. https://vpn.example.com:7776
  NETLOOM_TOKEN         personal API token (nlt_...)
  NETLOOM_CERT_SHA256   pin the server certificate (SHA-256 of the DER cert, hex,
                        colons allowed); replaces CA validation for self-signed certs
  NETLOOM_INSECURE=1    skip TLS verification (lab only)

Examples:
  NETLOOM_URL=https://vpn:7776 NETLOOM_TOKEN=nlt_... python3 netloomctl.py peers list
  netloomctl.py peers disable laptop-ana
  netloomctl.py --json peers show 12
  netloomctl.py enroll create --name servidores --uses 5 --days 7

Exit codes: 0 ok, 1 API or connection error, 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import ssl
import sys
import urllib.parse

VERSION = "1.0"

EXIT_OK, EXIT_API, EXIT_USAGE = 0, 1, 2


class ApiError(Exception):
    def __init__(self, status: int, detail: str = "") -> None:
        # status 0: no HTTP response at all (connection, TLS or pin failure)
        super().__init__(detail if not status else f"HTTP {status}: {detail}" if detail else f"HTTP {status}")
        self.status = status
        self.detail = detail


class UsageError(Exception):
    pass


def _detail(raw: bytes) -> str:
    """FastAPI errors are {"detail": str | [{"loc":..., "msg":...}]}; fall back to the raw body."""
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        detail = json.loads(text).get("detail", text)
    except (ValueError, AttributeError):
        return text[:300]
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(x) for x in item.get("loc", []) if x != "body")
                parts.append(f"{loc}: {item.get('msg', '')}" if loc else str(item.get("msg", "")))
            else:
                parts.append(str(item))
        return "; ".join(parts)
    return str(detail)


class HttpTransport:
    """HTTP(S) to the dashboard. With a pin, the certificate is checked before any byte is sent."""

    def __init__(self, url: str, cert_sha256: str = "", insecure: bool = False, timeout: float = 30) -> None:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise UsageError(f"invalid URL: {url!r} (expected http(s)://host[:port])")
        self.scheme, self.host, self.port = parts.scheme, parts.hostname, parts.port
        self.prefix = parts.path.rstrip("/")
        self.timeout = timeout
        self.pin = cert_sha256.replace(":", "").strip().lower()
        self.ctx = ssl.create_default_context()
        if insecure or self.pin:
            # With a pin the fingerprint replaces CA validation (self-signed server cert).
            self.ctx.check_hostname = False
            self.ctx.verify_mode = ssl.CERT_NONE

    def _connect(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                self.host, self.port or 443, context=self.ctx, timeout=self.timeout)
        else:
            conn = http.client.HTTPConnection(self.host, self.port or 80, timeout=self.timeout)
        conn.connect()
        if self.pin:
            der = conn.sock.getpeercert(binary_form=True) if self.scheme == "https" else None
            if not der or hashlib.sha256(der).hexdigest() != self.pin:
                conn.close()
                raise ApiError(0, "server certificate fingerprint does not match NETLOOM_CERT_SHA256")
        return conn

    def __call__(self, method: str, path: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
        try:
            conn = self._connect()
        except (OSError, ssl.SSLError, socket.timeout) as e:
            raise ApiError(0, f"cannot connect to {self.host}: {e}") from None
        try:
            conn.request(method, self.prefix + path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read()
        except (OSError, http.client.HTTPException) as e:
            raise ApiError(0, f"request failed: {e}") from None
        finally:
            conn.close()


class Client:
    """Dashboard API calls. `transport(method, path, headers, body) -> (status, body)` is swappable for tests."""

    def __init__(self, transport, token: str = "") -> None:
        self.transport = transport
        self.token = token

    def request(self, method: str, path: str, body=None, raw: bool = False, auth: bool = True):
        headers = {"Accept": "application/json", "User-Agent": f"netloomctl/{VERSION}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if auth:
            if not self.token:
                raise UsageError("no API token: set NETLOOM_TOKEN or pass --token")
            headers["Authorization"] = f"Bearer {self.token}"
        status, payload = self.transport(method, path, headers, data)
        if status >= 400:
            raise ApiError(status, _detail(payload))
        if raw:
            return payload
        if not payload:
            return None
        try:
            return json.loads(payload)
        except ValueError:
            raise ApiError(status, "unexpected non-JSON response (is NETLOOM_URL the dashboard URL?)") from None

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body=None, **kw):
        return self.request("POST", path, body=body, **kw)

    def delete(self, path: str, **kw):
        return self.request("DELETE", path, **kw)


# ── Output ──────────────────────────────────────────────────────────────────

def _cell(value) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ",".join(str(v) for v in value) or "-"
    text = str(value)
    # ISO timestamps: drop seconds fraction and the T for readability.
    if len(text) >= 19 and text[4] == "-" and text[10] == "T":
        text = text[:16].replace("T", " ")
    return text


def format_table(rows: list[dict], columns: list[tuple[str, str]]) -> str:
    """columns: (header, key). Plain aligned text, no colours, safe to pipe to grep/awk."""
    if not rows:
        return "(none)"
    cells = [[_cell(row.get(key)) for _, key in columns] for row in rows]
    headers = [h for h, _ in columns]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(headers)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in cells]
    return "\n".join(lines)


def format_record(record: dict, keys: list[str] | None = None) -> str:
    keys = keys or list(record)
    width = max((len(k) for k in keys), default=0)
    return "\n".join(f"{k.ljust(width)}  {_cell(record.get(k))}" for k in keys)


class Output:
    def __init__(self, as_json: bool, stream=None) -> None:
        self.as_json = as_json
        self.stream = stream or sys.stdout

    def write(self, text: str) -> None:
        self.stream.write(text if text.endswith("\n") else text + "\n")

    def table(self, rows, columns) -> None:
        self.write(json.dumps(rows, indent=2, default=str) if self.as_json else format_table(rows, columns))

    def record(self, record, keys=None) -> None:
        self.write(json.dumps(record, indent=2, default=str) if self.as_json else format_record(record, keys))

    def message(self, text: str, data=None) -> None:
        if self.as_json:
            self.write(json.dumps(data if data is not None else {"message": text}, indent=2, default=str))
        else:
            self.write(text)


PEER_COLUMNS = [("ID", "id"), ("NAME", "name"), ("TYPE", "peer_type"), ("IP", "assigned_ip"),
                ("ENABLED", "is_enabled"), ("ONLINE", "is_online"), ("SYNC", "sync_status"), ("OWNER", "owner")]
PEER_KEYS = ["id", "name", "peer_type", "device_type", "os", "description", "owner", "assigned_ip",
             "tunnel_mode", "remote_subnets", "dns", "public_key", "key_source", "is_enabled", "is_online",
             "sync_status", "sync_message", "last_handshake", "last_seen_at", "group_ids", "created_at"]
USER_COLUMNS = [("ID", "id"), ("USERNAME", "username"), ("EMAIL", "email"), ("ADMIN", "is_admin"),
                ("ACTIVE", "is_active"), ("SOURCE", "auth_source"), ("LAST LOGIN", "last_login_at")]
NETWORK_COLUMNS = [("ID", "id"), ("NAME", "name"), ("SUBNET", "subnet"), ("TYPE", "network_type"),
                   ("NAT", "nat_enabled"), ("PEERS", "peer_count")]
GROUP_COLUMNS = [("ID", "id"), ("NAME", "name"), ("MEMBERS", "member_count"), ("DESCRIPTION", "description")]
ENROLL_COLUMNS = [("ID", "id"), ("NAME", "name"), ("PREFIX", "key_prefix"), ("USES", "uses"),
                  ("MAX", "max_uses"), ("STATUS", "status"), ("EXPIRES", "expires_at"), ("CREATED", "created_at")]
TOKEN_COLUMNS = [("ID", "id"), ("NAME", "name"), ("PREFIX", "prefix"), ("STATUS", "status"),
                 ("CREATED", "created_at"), ("LAST USED", "last_used_at"), ("EXPIRES", "expires_at")]


# ── Commands ────────────────────────────────────────────────────────────────

def resolve_peer(client: Client, ref: str) -> dict:
    """A peer by numeric id or by (case-insensitive) exact name."""
    if ref.isdigit():
        return client.get(f"/api/peers/{int(ref)}")
    matches = [p for p in client.get("/api/peers") if str(p.get("name", "")).lower() == ref.lower()]
    if not matches:
        raise ApiError(404, f"no peer named {ref!r}")
    if len(matches) > 1:
        ids = ", ".join(str(p["id"]) for p in matches)
        raise ApiError(409, f"several peers are named {ref!r} (ids {ids}); use the id")
    return matches[0]


def cmd_peers_list(client, out, args):
    peers = client.get("/api/peers")
    if args.type:
        peers = [p for p in peers if p.get("peer_type") == args.type]
    out.table(peers, PEER_COLUMNS)


def cmd_peers_show(client, out, args):
    out.record(resolve_peer(client, args.peer), PEER_KEYS)


def _set_enabled(client, out, args, enabled: bool):
    peer = resolve_peer(client, args.peer)
    state = "enabled" if enabled else "disabled"
    if bool(peer.get("is_enabled")) == enabled:
        out.message(f"peer {peer['name']} (id {peer['id']}) is already {state}", peer)
        return
    peer = client.post(f"/api/peers/{peer['id']}/toggle")
    out.message(f"peer {peer['name']} (id {peer['id']}) {state}", peer)


def cmd_peers_enable(client, out, args):
    _set_enabled(client, out, args, True)


def cmd_peers_disable(client, out, args):
    _set_enabled(client, out, args, False)


def cmd_peers_delete(client, out, args):
    peer = resolve_peer(client, args.peer)
    if not args.yes:
        if not sys.stdin.isatty():
            raise UsageError("refusing to delete without confirmation: pass --yes")
        answer = input(f"Delete peer {peer['name']} (id {peer['id']}, {peer.get('assigned_ip')})? [y/N] ")
        if answer.strip().lower() not in ("y", "yes", "s", "si", "sí"):
            out.message("aborted", {"deleted": False})
            return
    result = client.delete(f"/api/peers/{peer['id']}") or {}
    out.message(result.get("message") or f"peer {peer['name']} deleted", {"deleted": True, "id": peer["id"]})


def cmd_peers_config(client, out, args):
    peer = resolve_peer(client, args.peer)
    config = client.get(f"/api/peers/{peer['id']}/config", raw=True)
    if args.output and args.output != "-":
        # The file holds a private key: create it owner-only.
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(config)
        sys.stderr.write(f"wrote {args.output}\n")
    else:
        out.stream.write(config.decode("utf-8", errors="replace"))


def cmd_users_list(client, out, args):
    out.table(client.get("/api/v1/users"), USER_COLUMNS)


def cmd_networks_list(client, out, args):
    out.table(client.get("/api/networks"), NETWORK_COLUMNS)


def cmd_groups_list(client, out, args):
    out.table(client.get("/api/groups"), GROUP_COLUMNS)


def cmd_enroll_list(client, out, args):
    out.table(client.get("/api/enrollment-keys"), ENROLL_COLUMNS)


def enroll_payload(args) -> dict:
    """--uses 1 = single use (default), N > 1 = reusable N times, 0 = reusable without limit.
    --days N = expires in N days (default 1), 0 = never expires."""
    if args.uses < 0 or args.days < 0:
        raise UsageError("--uses and --days must be >= 0")
    body = {"name": args.name, "reusable": args.uses != 1,
            "max_uses": args.uses if args.uses > 1 else None,
            "expires_in_hours": args.days * 24 if args.days else None,
            "tunnel_mode": args.tunnel_mode, "device_type": args.device_type}
    if args.group:
        body["group_ids"] = args.group
    return body


def cmd_enroll_create(client, out, args):
    key = client.post("/api/enrollment-keys", enroll_payload(args))
    if out.as_json:
        out.record(key)
        return
    out.write(f"Enrollment key {key['name']!r} created (id {key['id']}). It is shown only once:\n\n"
              f"  {key['key']}\n")


def cmd_status(client, out, args):
    health = client.get("/api/system/health", auth=False)
    if client.token:
        me = client.get("/api/auth/me")
        health = {**health, "user": me.get("username"), "admin": me.get("is_admin")}
    out.record(health)


def cmd_tokens_list(client, out, args):
    out.table(client.get("/api/tokens"), TOKEN_COLUMNS)


def cmd_tokens_create(client, out, args):
    if args.days is not None and args.days < 1:
        raise UsageError("--days must be >= 1 (omit it for a token that does not expire)")
    token = client.post("/api/tokens", {"name": args.name, "expires_in_days": args.days})
    if out.as_json:
        out.record(token)
        return
    out.write(f"API token {token['name']!r} created (id {token['id']}). It is shown only once:\n\n"
              f"  {token['token']}\n")


def cmd_tokens_revoke(client, out, args):
    client.delete(f"/api/tokens/{args.id}")
    out.message(f"token {args.id} revoked", {"revoked": True, "id": args.id})


# ── Argument parsing ────────────────────────────────────────────────────────

class _Parser(argparse.ArgumentParser):
    def error(self, message):  # exit code 2 with usage, like argparse, but testable
        raise UsageError(f"{self.prog}: {message}")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="netloomctl", description="NetLoom command-line client.",
                epilog="Environment: NETLOOM_URL, NETLOOM_TOKEN, NETLOOM_CERT_SHA256, NETLOOM_INSECURE=1")
    p.add_argument("--url", help="dashboard URL (env NETLOOM_URL)")
    p.add_argument("--token", help="API token nlt_... (env NETLOOM_TOKEN)")
    p.add_argument("--cert-sha256", help="pin the server certificate (env NETLOOM_CERT_SHA256)")
    p.add_argument("--insecure", action="store_true", help="skip TLS verification (env NETLOOM_INSECURE=1)")
    p.add_argument("--json", action="store_true", help="print JSON instead of tables")
    p.add_argument("--version", action="version", version=f"netloomctl {VERSION}")
    sub = p.add_subparsers(dest="group", metavar="COMMAND", parser_class=_Parser)
    sub.required = True

    def group(name, help_text):
        g = sub.add_parser(name, help=help_text)
        s = g.add_subparsers(dest="action", metavar="ACTION", parser_class=_Parser)
        s.required = True
        return s

    peers = group("peers", "WireGuard peers")
    sp = peers.add_parser("list", help="list peers")
    sp.add_argument("--type", choices=["roadwarrior", "branch_office"], help="only this peer type")
    sp.set_defaults(func=cmd_peers_list)
    for action, func, help_text in (("show", cmd_peers_show, "show one peer"),
                                    ("enable", cmd_peers_enable, "enable a peer"),
                                    ("disable", cmd_peers_disable, "disable a peer")):
        sp = peers.add_parser(action, help=help_text)
        sp.add_argument("peer", help="peer id or name")
        sp.set_defaults(func=func)
    sp = peers.add_parser("delete", help="delete a peer")
    sp.add_argument("peer", help="peer id or name")
    sp.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    sp.set_defaults(func=cmd_peers_delete)
    sp = peers.add_parser("config", help="download the WireGuard config (server-held keys only)")
    sp.add_argument("peer", help="peer id or name")
    sp.add_argument("-o", "--output", help="write to this file (mode 600) instead of stdout")
    sp.set_defaults(func=cmd_peers_config)

    for name, func, help_text in (("users", cmd_users_list, "users"),
                                  ("networks", cmd_networks_list, "networks"),
                                  ("groups", cmd_groups_list, "groups")):
        g = group(name, help_text)
        g.add_parser("list", help=f"list {help_text}").set_defaults(func=func)

    enroll = group("enroll", "enrollment keys for unattended machines")
    enroll.add_parser("list", help="list enrollment keys").set_defaults(func=cmd_enroll_list)
    sp = enroll.add_parser("create", help="create an enrollment key")
    sp.add_argument("--name", required=True)
    sp.add_argument("--uses", type=int, default=1, help="1 = single use (default), N = N uses, 0 = unlimited")
    sp.add_argument("--days", type=int, default=1, help="days until it expires (default 1), 0 = never")
    sp.add_argument("--group", type=int, action="append", help="group id for the machines (repeatable)")
    sp.add_argument("--tunnel-mode", choices=["split", "full"], default="split")
    sp.add_argument("--device-type", choices=["server", "laptop", "router"], default="server")
    sp.set_defaults(func=cmd_enroll_create)

    sp = sub.add_parser("status", help="server health (and who the token belongs to)")
    sp.set_defaults(func=cmd_status)

    tokens = group("tokens", "personal API tokens")
    tokens.add_parser("list", help="list your tokens").set_defaults(func=cmd_tokens_list)
    sp = tokens.add_parser("create", help="create a token (shown once)")
    sp.add_argument("--name", required=True)
    sp.add_argument("--days", type=int, help="days until it expires (default: never)")
    sp.set_defaults(func=cmd_tokens_create)
    sp = tokens.add_parser("revoke", help="revoke a token")
    sp.add_argument("id", type=int)
    sp.set_defaults(func=cmd_tokens_revoke)
    return p


def main(argv=None, transport=None, env=None, stdout=None, stderr=None) -> int:
    env = os.environ if env is None else env
    stderr = stderr or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except UsageError as e:
        build_parser().print_usage(stderr)
        stderr.write(f"{e}\n")
        return EXIT_USAGE
    except SystemExit as e:  # --help / --version
        return int(e.code or 0)

    out = Output(args.json, stdout)
    try:
        if transport is None:
            url = args.url or env.get("NETLOOM_URL", "")
            if not url:
                raise UsageError("no server URL: set NETLOOM_URL or pass --url")
            transport = HttpTransport(
                url,
                cert_sha256=args.cert_sha256 or env.get("NETLOOM_CERT_SHA256", ""),
                insecure=args.insecure or env.get("NETLOOM_INSECURE") == "1",
            )
        client = Client(transport, token=args.token or env.get("NETLOOM_TOKEN", ""))
        args.func(client, out, args)
    except UsageError as e:
        stderr.write(f"netloomctl: {e}\n")
        return EXIT_USAGE
    except ApiError as e:
        stderr.write(f"error: {e}\n")
        return EXIT_API
    except KeyboardInterrupt:
        return 130
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
