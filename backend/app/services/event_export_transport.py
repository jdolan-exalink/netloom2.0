"""Event export transports (docs/SIEM.md): HTTPS webhook and syslog (RFC 5424, UDP/TCP/TLS).

No database here. Every send resolves the host and refuses loopback, link-local (cloud metadata),
multicast and similar addresses; error texts never include the URL (it may carry a key).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
import ssl
import time
from datetime import datetime

import httpx

from app.config import settings
from app.version import VERSION

TIMEOUT = 10.0
SIGNATURE_HEADER = "X-NetLoom-Signature"
USER_AGENT = f"NetLoom/{VERSION} (event-export)"

# Syslog severities (RFC 5424) and CEF severities (0-10) per event severity.
SYSLOG_SEVERITY = {"critical": 2, "error": 3, "warning": 4, "info": 6}
CEF_SEVERITY = {"critical": 10, "error": 8, "warning": 6, "info": 3}


class DeliveryError(Exception):
    """A send that did not reach the destination; the message is safe to store and show."""


# --- address checks ------------------------------------------------------------------------

_ZERO_NET = ipaddress.ip_network("0.0.0.0/8")


def blocked_address(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address) and addr in _ZERO_NET:
        return True
    return addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified or addr.is_reserved


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def safe_addresses(host: str, port: int) -> list[str]:
    """The host's addresses, or DeliveryError if it doesn't resolve or any address is off limits."""
    try:
        ips = _resolve(host.strip("[]"), port)
    except (OSError, UnicodeError) as exc:
        raise DeliveryError(f"No se pudo resolver {host}") from exc
    if not ips:
        raise DeliveryError(f"No se pudo resolver {host}")
    for ip in ips:
        if blocked_address(ip):
            raise DeliveryError(f"{host} apunta a una dirección no permitida ({ip})")
    return ips


# --- webhook -------------------------------------------------------------------------------

def signature(secret: str, body: bytes, ts: int) -> str:
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def webhook_body(events: list[dict], fmt: str) -> tuple[bytes, str]:
    if fmt == "ndjson":
        return ("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events)).encode(), "application/x-ndjson"
    return json.dumps(events, separators=(",", ":")).encode(), "application/json"


def _http_client() -> httpx.Client:
    # No redirects: the auth header and the events only go to the configured host.
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False)


def send_webhook(cfg: dict, header_value: str | None, hmac_secret: str | None, events: list[dict]) -> None:
    url = httpx.URL(cfg["url"])
    if url.scheme != "https" or not url.host:
        raise DeliveryError("La URL tiene que ser https://")
    safe_addresses(url.host, url.port or 443)
    body, ctype = webhook_body(events, cfg.get("format") or "json")
    headers = {"Content-Type": ctype, "User-Agent": USER_AGENT}
    if cfg.get("header_name") and header_value:
        headers[cfg["header_name"]] = header_value
    if hmac_secret:
        headers[SIGNATURE_HEADER] = signature(hmac_secret, body, int(time.time()))
    try:
        with _http_client() as client:
            resp = client.post(url, content=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise DeliveryError("Tiempo de espera agotado (10 s)") from exc
    except httpx.HTTPError as exc:
        raise DeliveryError(f"Error de conexión ({type(exc).__name__})") from exc
    if 300 <= resp.status_code < 400:
        raise DeliveryError(f"HTTP {resp.status_code}: las redirecciones no se siguen")
    if not 200 <= resp.status_code < 300:
        raise DeliveryError(f"HTTP {resp.status_code}")


# --- syslog --------------------------------------------------------------------------------

def _printable(value: str, limit: int) -> str:
    out = "".join(c for c in value if 33 <= ord(c) <= 126)[:limit]
    return out or "-"


def _hostname() -> str:
    host = (settings.server_endpoint or "").strip()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    return _printable(host or socket.gethostname(), 255)


def _cef_header(value) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _cef_value(value) -> str:
    return (str(value).replace("\\", "\\\\").replace("=", "\\=")
            .replace("\r", "\\r").replace("\n", "\\n"))


def cef(event: dict) -> str:
    actor, target = event.get("actor") or {}, event.get("target") or {}
    sev = CEF_SEVERITY.get(event.get("severity") or "info", 3)
    ext: list[tuple[str, object]] = []
    ts = event.get("timestamp")
    if ts:
        ext.append(("rt", int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)))
    ext.append(("externalId", event.get("id")))
    ext.append(("act", event.get("action")))
    for key, value in (("suser", actor.get("username")), ("suid", actor.get("user_id")), ("src", actor.get("ip"))):
        if value is not None:
            if key == "src":
                try:
                    ipaddress.ip_address(value)
                except ValueError:
                    continue
            ext.append((key, value))
    ext += [("cn1Label", "orgId"), ("cn1", event.get("org_id")), ("cs1Label", "orgName"), ("cs1", event.get("org_name"))]
    if target.get("type") is not None:
        ext += [("cs2Label", "targetType"), ("cs2", target.get("type"))]
    if target.get("id") is not None:
        ext += [("cn2Label", "targetId"), ("cn2", target.get("id"))]
    if target.get("name") is not None:
        ext += [("cs3Label", "targetName"), ("cs3", target.get("name"))]
    if event.get("details"):
        ext += [("cs4Label", "details"), ("cs4", json.dumps(event["details"], separators=(",", ":"), ensure_ascii=False))]
    ext_text = " ".join(f"{k}={_cef_value(v)}" for k, v in ext if v is not None)
    action = _cef_header(event.get("action") or "-")
    return f"CEF:0|NetLoom|NetLoom|{_cef_header(VERSION)}|{action}|{action}|{sev}|{ext_text}"


def syslog_message(cfg: dict, event: dict) -> bytes:
    facility = int(cfg.get("facility", 13))
    pri = facility * 8 + SYSLOG_SEVERITY.get(event.get("severity") or "info", 6)
    payload = cef(event) if cfg.get("format") == "cef" else json.dumps(event, separators=(",", ":"), ensure_ascii=False)
    header = f"<{pri}>1 {event.get('timestamp') or '-'} {_hostname()} netloom - {_printable(event.get('action') or '', 32)} -"
    return f"{header} {payload}".encode()


def _tls_context(ca_pem: str | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if ca_pem:
        ctx.load_verify_locations(cadata=ca_pem)
    return ctx


def _udp_send(ip: str, port: int, datagrams: list[bytes]) -> None:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(TIMEOUT)
        for d in datagrams:
            sock.sendto(d, (ip, port))


def _tcp_send(ip: str, port: int, host: str, payload: bytes, tls: bool, ca_pem: str | None) -> None:
    sock = socket.create_connection((ip, port), timeout=TIMEOUT)
    try:
        if tls:
            sock = _tls_context(ca_pem).wrap_socket(sock, server_hostname=host)
        sock.sendall(payload)
    finally:
        sock.close()


def send_syslog(cfg: dict, events: list[dict]) -> None:
    host, port, transport = cfg["host"], int(cfg["port"]), cfg.get("transport") or "udp"
    ip = safe_addresses(host, port)[0]
    messages = [syslog_message(cfg, e) for e in events]
    try:
        if transport == "udp":
            _udp_send(ip, port, messages)
        else:
            # RFC 6587 octet counting: "<length> <message>", so messages may contain newlines.
            payload = b"".join(str(len(m)).encode() + b" " + m for m in messages)
            _tcp_send(ip, port, host.strip("[]"), payload, transport == "tls", cfg.get("ca_pem"))
    except ssl.SSLError as exc:
        raise DeliveryError(f"Error de TLS ({exc.reason or type(exc).__name__})") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise DeliveryError("Tiempo de espera agotado (10 s)") from exc
    except OSError as exc:
        raise DeliveryError(f"Error de conexión ({exc.strerror or type(exc).__name__})") from exc
