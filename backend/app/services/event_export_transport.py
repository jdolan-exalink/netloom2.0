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
# Cloud metadata services outside link-local. Only these exact addresses: blocking all of
# 100.64.0.0/10 (Alibaba's range) would also block carrier-grade NAT, where a SIEM can live.
METADATA_IPS = {
    ipaddress.ip_address("100.100.100.200"),  # Alibaba Cloud
    ipaddress.ip_address("fd00:ec2::254"),  # AWS IMDS over IPv6
    ipaddress.ip_address("192.0.0.192"),  # Oracle Cloud (legacy)
}


def blocked_address(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address) and addr in _ZERO_NET:
        return True
    if addr in METADATA_IPS:
        return True
    return addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified or addr.is_reserved


def _resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def pinned_address(host: str, port: int) -> str:
    """The address to connect to: the first allowed one the host resolves to. Callers connect to
    this exact IP (never resolving again), so a DNS answer that changes between the check and the
    connection (rebinding) can't send the request anywhere else."""
    try:
        ips = _resolve(host.strip("[]"), port)
    except (OSError, UnicodeError) as exc:
        raise DeliveryError(f"No se pudo resolver {host}") from exc
    if not ips:
        raise DeliveryError(f"No se pudo resolver {host}")
    allowed = [ip for ip in ips if not blocked_address(ip)]
    if not allowed:
        raise DeliveryError(f"{host} apunta a una dirección no permitida ({ips[0]})")
    return allowed[0]


# --- webhook -------------------------------------------------------------------------------

# 4xx answers that are about the request itself, not about the destination being busy.
_RETRY_AS_BATCH = {408, 429}


def signature(secret: str, body: bytes, ts: int) -> str:
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def webhook_body(events: list[dict], fmt: str) -> tuple[bytes, str]:
    if fmt == "ndjson":
        return ("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events)).encode(), "application/x-ndjson"
    return json.dumps(events, separators=(",", ":")).encode(), "application/json"


def _http_client() -> httpx.Client:
    # No redirects: the auth header and the events only go to the configured host.
    # No proxy from the environment: the connection goes to the address that was checked.
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False, trust_env=False)


class _Rejected(DeliveryError):
    """The destination answered 4xx (not 408/429): something in this request, not the destination."""


def _post(cfg: dict, header_value: str | None, hmac_secret: str | None, events: list[dict]) -> None:
    url = httpx.URL(cfg["url"])
    if url.scheme != "https" or not url.host:
        raise DeliveryError("La URL tiene que ser https://")
    name = url.host
    ip = pinned_address(name, url.port or 443)
    body, ctype = webhook_body(events, cfg.get("format") or "json")
    headers = {"Host": name if url.port is None else f"{name}:{url.port}",
               "Content-Type": ctype, "User-Agent": USER_AGENT}
    if cfg.get("header_name") and header_value:
        headers[cfg["header_name"]] = header_value
    if hmac_secret:
        headers[SIGNATURE_HEADER] = signature(hmac_secret, body, int(time.time()))
    try:
        with _http_client() as client:
            # Connect to the checked IP; TLS still sends and verifies the certificate for `name`.
            request = client.build_request("POST", url.copy_with(host=ip), content=body, headers=headers,
                                           extensions={"sni_hostname": name})
            resp = client.send(request)
    except httpx.TimeoutException as exc:
        raise DeliveryError("Tiempo de espera agotado (10 s)") from exc
    except httpx.HTTPError as exc:
        raise DeliveryError(f"Error de conexión ({type(exc).__name__})") from exc
    if 300 <= resp.status_code < 400:
        raise DeliveryError(f"HTTP {resp.status_code}: las redirecciones no se siguen")
    if 400 <= resp.status_code < 500 and resp.status_code not in _RETRY_AS_BATCH:
        raise _Rejected(f"HTTP {resp.status_code}")
    if not 200 <= resp.status_code < 300:
        raise DeliveryError(f"HTTP {resp.status_code}")


def send_webhook(cfg: dict, header_value: str | None, hmac_secret: str | None,
                 events: list[dict]) -> list[str | None]:
    """One POST for the batch. Per event: None (delivered) or its error. Raises DeliveryError when
    the whole batch failed the same way. A 4xx that isn't 408/429 may be one bad event, so the
    batch is retried one event at a time and only the rejected ones fail."""
    try:
        _post(cfg, header_value, hmac_secret, events)
        return [None] * len(events)
    except _Rejected:
        if len(events) == 1:
            raise
    results: list[str | None] = []
    for event in events:
        try:
            _post(cfg, header_value, hmac_secret, [event])
            results.append(None)
        except DeliveryError as exc:
            results.append(str(exc))
    return results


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


UDP_MAX = 60_000  # one datagram, with room for IP/UDP headers under 64 KB
TCP_MAX = 256 * 1024
_TRUNCATED_KEYS = ("details", "changes")


def _render(cfg: dict, event: dict) -> bytes:
    facility = int(cfg.get("facility", 13))
    pri = facility * 8 + SYSLOG_SEVERITY.get(event.get("severity") or "info", 6)
    payload = cef(event) if cfg.get("format") == "cef" else json.dumps(event, separators=(",", ":"), ensure_ascii=False)
    header = f"<{pri}>1 {event.get('timestamp') or '-'} {_hostname()} netloom - {_printable(event.get('action') or '', 32)} -"
    return f"{header} {payload}".encode()


def syslog_message(cfg: dict, event: dict, limit: int | None = None) -> bytes:
    """The RFC 5424 message. Over `limit` bytes, `details` and `changes` are replaced by a marker
    ({"truncated": true, "bytes": <original size>}); long names are cut; as a last resort the
    message itself is cut."""
    if limit is None:
        limit = UDP_MAX if (cfg.get("transport") or "udp") == "udp" else TCP_MAX
    msg = _render(cfg, event)
    if len(msg) <= limit:
        return msg
    smaller = dict(event)
    for key in _TRUNCATED_KEYS:
        if smaller.get(key) is not None:
            size = len(json.dumps(smaller[key], separators=(",", ":"), ensure_ascii=False).encode())
            smaller[key] = {"truncated": True, "bytes": size}
    msg = _render(cfg, smaller)
    if len(msg) > limit:
        for part, field in (("target", "name"), ("actor", "username")):
            if isinstance(smaller.get(part), dict) and isinstance(smaller[part].get(field), str):
                smaller[part] = dict(smaller[part], **{field: smaller[part][field][:256]})
        msg = _render(cfg, smaller)
    return msg[:limit]


def _tls_context(ca_pem: str | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if ca_pem:
        ctx.load_verify_locations(cadata=ca_pem)
    return ctx


def _os_error(exc: OSError) -> str:
    if isinstance(exc, ssl.SSLError):
        return f"Error de TLS ({exc.reason or type(exc).__name__})"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "Tiempo de espera agotado (10 s)"
    return f"Error de conexión ({exc.strerror or type(exc).__name__})"


def _udp_send(ip: str, port: int, datagrams: list[bytes]) -> list[str | None]:
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    results: list[str | None] = []
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(TIMEOUT)
        for d in datagrams:
            try:
                sock.sendto(d, (ip, port))
                results.append(None)
            except OSError as exc:
                results.append(_os_error(exc))
    return results


def _tcp_send(ip: str, port: int, host: str, frames: list[bytes], tls: bool, ca_pem: str | None) -> list[str | None]:
    """One connection, one frame per message. A failure while connecting fails the batch (raises);
    one while sending fails that message and the ones after it (the ones before were sent)."""
    sock = socket.create_connection((ip, port), timeout=TIMEOUT)
    try:
        if tls:
            sock = _tls_context(ca_pem).wrap_socket(sock, server_hostname=host)
        results: list[str | None] = []
        for i, frame in enumerate(frames):
            try:
                sock.sendall(frame)
                results.append(None)
            except OSError as exc:
                results += [_os_error(exc)] * (len(frames) - i)
                break
        return results
    finally:
        sock.close()


def send_syslog(cfg: dict, events: list[dict]) -> list[str | None]:
    """Per event: None (sent) or its error. Raises DeliveryError when nothing could be sent."""
    host, port, transport = cfg["host"], int(cfg["port"]), cfg.get("transport") or "udp"
    ip = pinned_address(host, port)
    messages = [syslog_message(cfg, e) for e in events]
    try:
        if transport == "udp":
            return _udp_send(ip, port, messages)
        # RFC 6587 octet counting: "<length> <message>", so messages may contain newlines.
        frames = [str(len(m)).encode() + b" " + m for m in messages]
        return _tcp_send(ip, port, host.strip("[]"), frames, transport == "tls", cfg.get("ca_pem"))
    except OSError as exc:
        raise DeliveryError(_os_error(exc)) from exc
