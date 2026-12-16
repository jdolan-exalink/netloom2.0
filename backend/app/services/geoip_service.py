"""Country of a public IP for location posture checks (docs/CLIENT_API.md, "Device posture").

Reads a MaxMind DB country file (GeoLite2-Country or DB-IP Country Lite) that the admin provides
at ``NETLOOM_GEOIP_DB_PATH`` (default: ``geoip-country.mmdb`` next to the NetLoom database).
NetLoom never bundles nor downloads one (license terms). Without a database every country is
unknown, and checks that ask for a location fail.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

# Why a country is unknown (shown to the admin in the failure message).
NO_IP, NOT_PUBLIC, NO_DATABASE, NOT_FOUND = "no_ip", "not_public", "no_database", "not_found"

_lock = threading.Lock()
_reader = None
_signature: tuple | None = None  # (path, mtime_ns, size) of the loaded file; None: never looked
_error: str | None = None


def db_path() -> str:
    if settings.geoip_db_path:
        return settings.geoip_db_path
    return str(Path(settings.db_path).parent / "geoip-country.mmdb")


def reset() -> None:
    """Forget the loaded database (tests; the next use loads it again)."""
    global _reader, _signature, _error
    with _lock:
        if _reader is not None:
            try:
                _reader.close()
            except Exception:  # noqa: BLE001
                pass
        _reader, _signature, _error = None, None, None


def _file_signature(path: str) -> tuple:
    try:
        st = Path(path).stat()
    except OSError:
        return (path, None, None)
    return (path, st.st_mtime_ns, st.st_size)


def reload_if_changed() -> bool:
    """Open the database again when its file appeared, changed or went away. True when what is
    loaded changed (the caller re-evaluates location checks)."""
    global _reader, _signature, _error
    path = db_path()
    sig = _file_signature(path)
    with _lock:
        if sig == _signature:
            return False
        old = _reader
        _reader, _error = None, None
        if sig[1] is not None:
            try:
                import maxminddb
                _reader = maxminddb.open_database(path)
            except Exception as exc:  # noqa: BLE001  a broken or foreign file: no database
                _error = str(exc) or exc.__class__.__name__
                logger.warning("GeoIP database %s could not be opened: %s", path, _error)
        _signature = sig
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        return True


def _current():
    if _signature is None:
        reload_if_changed()
    return _reader


def public_ip(text: str | None, exclude=()) -> str | None:
    """The address in ``text`` (an IP or a WireGuard endpoint ``ip:port`` / ``[ip6]:port``) when it
    is public; None for private, CGNAT, loopback, link-local or unparsable addresses, and for those
    inside ``exclude`` (the VPN's own subnets: a request that came through the tunnel)."""
    ip = _parse(text)
    if ip is None or not ip.is_global:
        return None
    if any(ip.version == net.version and ip in net for net in exclude):
        return None
    return str(ip)


def _parse(text: str | None):
    if not text or not isinstance(text, str):
        return None
    host = text.strip()
    if host.startswith("["):  # [ip6]:port
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:  # ip4:port
        host = host.split(":", 1)[0]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def lookup(ip_text: str | None) -> tuple[str | None, str | None]:
    """``(country, None)`` with an ISO 3166-1 alpha-2 code, or ``(None, reason)``."""
    ip = _parse(ip_text)
    if ip is None:
        return None, NO_IP
    if not ip.is_global:
        return None, NOT_PUBLIC
    reader = _current()
    if reader is None:
        return None, NO_DATABASE
    try:
        record = reader.get(str(ip))
    except Exception:  # noqa: BLE001  e.g. an IPv6 address in an IPv4-only database
        record = None
    code = None
    if isinstance(record, dict):
        for key in ("country", "registered_country"):
            value = record.get(key)
            if isinstance(value, dict) and isinstance(value.get("iso_code"), str):
                code = value["iso_code"].upper()
                break
    return (code, None) if code else (None, NOT_FOUND)


def status() -> dict:
    """For Access → Posture: is a database loaded, which one and when was it built."""
    reader = _current()
    out = {"loaded": reader is not None, "path": db_path(), "database_type": None, "build_date": None,
           "error": _error}
    if reader is not None:
        meta = reader.metadata()
        out["database_type"] = meta.database_type
        out["build_date"] = datetime.fromtimestamp(meta.build_epoch, timezone.utc).date().isoformat()
    return out
