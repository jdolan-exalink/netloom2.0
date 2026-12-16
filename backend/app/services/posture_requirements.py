"""Location, network range and running-process requirements of posture checks
(docs/CLIENT_API.md, "Device posture"). ``posture_service.evaluate`` calls ``failures`` with the
check, the device's report and where its traffic comes from (``Source``)."""
from __future__ import annotations

import ipaddress
import re
from typing import NamedTuple

ACTIONS = ("allow", "deny")
PROCESS_PLATFORMS = ("windows", "macos", "linux")  # mobile apps cannot see other processes
MAX_COUNTRIES, MAX_CIDRS, MAX_PROCESSES, MAX_PROCESS_LEN = 250, 64, 16, 512
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
MAX_REPORTED_PROCESSES = 64  # what an app reports and what GET /config may ask, per organization
# ISO 3166-1 alpha-2 (officially assigned) plus XK (Kosovo, used by MaxMind and DB-IP).
COUNTRIES = frozenset((
    "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ "
    "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR "
    "GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO "
    "JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR "
    "MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO "
    "RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV "
    "TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW XK"
).split())


class Source(NamedTuple):
    """The device's public source IP as the hub sees it and its country (``reason`` says why the
    country is unknown: geoip_service.NO_IP, NOT_PUBLIC, NO_DATABASE, NOT_FOUND)."""
    ip: str | None
    country: str | None
    reason: str | None


# --- validation (API input) ---------------------------------------------------------------------

def _strings(value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("Se esperaba una lista de textos")
    return value


def _mapping(value) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Se esperaba un objeto")
    return value


def _action(value) -> str:
    if value not in ACTIONS:
        raise ValueError("La acción es allow o deny")
    return value


def clean_location(value: dict | None) -> dict | None:
    """``{"action": "allow"|"deny", "countries": ["AR"]}``; no countries: no requirement (None)."""
    if not value:
        return None
    value = _mapping(value)
    action = _action(value.get("action"))
    countries: list[str] = []
    for code in _strings(value.get("countries")):
        code = code.strip().upper()
        if not COUNTRY_RE.match(code) or code not in COUNTRIES:
            raise ValueError(f"Código de país inválido: {code} (dos letras, ISO 3166-1)")
        if code not in countries:
            countries.append(code)
    if len(countries) > MAX_COUNTRIES:
        raise ValueError("Demasiados países")
    return {"action": action, "countries": countries} if countries else None


def _cidrs(values) -> list[str]:
    out: list[str] = []
    for text in _strings(values):
        try:
            net = ipaddress.ip_network(text.strip(), strict=False)
        except ValueError:
            raise ValueError(f"Rango inválido: {text}") from None
        if str(net) not in out:
            out.append(str(net))
    if len(out) > MAX_CIDRS:
        raise ValueError("Demasiados rangos")
    return out


def clean_network(value: dict | None) -> dict | None:
    """``{"public": {"action", "cidrs"} | None, "local": {...} | None}``; nothing left: None."""
    if not value:
        return None
    value = _mapping(value)
    out = {}
    for key in ("public", "local"):
        part = value.get(key)
        if part:
            part = _mapping(part)
            action = _action(part.get("action"))
            cidrs = _cidrs(part.get("cidrs"))
            out[key] = {"action": action, "cidrs": cidrs} if cidrs else None
        else:
            out[key] = None
    return out if any(out.values()) else None


def clean_processes(value: dict | None) -> dict[str, list[str]]:
    """``{"windows": ["C:\\...\\agent.exe"], ...}``: names or full paths, per desktop platform."""
    out: dict[str, list[str]] = {}
    for platform, names in _mapping(value or {}).items():
        if platform not in PROCESS_PLATFORMS:
            raise ValueError(f"Plataforma sin procesos: {platform} (solo windows, macos, linux)")
        clean: list[str] = []
        for name in _strings(names):
            name = name.strip()
            if len(name) > MAX_PROCESS_LEN:
                raise ValueError(f"Proceso demasiado largo (máximo {MAX_PROCESS_LEN} caracteres)")
            if name and name not in clean:
                clean.append(name)
        if len(clean) > MAX_PROCESSES:
            raise ValueError(f"Máximo {MAX_PROCESSES} procesos por plataforma")
        if clean:
            out[platform] = clean
    return out


# --- reading a stored check --------------------------------------------------------------------

def location(cfg) -> dict | None:
    value = getattr(cfg, "posture_location", None)
    return value if isinstance(value, dict) and value.get("countries") else None


def network(cfg, key: str) -> dict | None:
    value = getattr(cfg, "posture_network", None)
    part = value.get(key) if isinstance(value, dict) else None
    return part if isinstance(part, dict) and part.get("cidrs") else None


def processes(cfg) -> dict[str, list[str]]:
    value = getattr(cfg, "posture_processes", None)
    if not isinstance(value, dict):
        return {}
    return {k: [n for n in v if isinstance(n, str)] for k, v in value.items()
            if k in PROCESS_PLATFORMS and isinstance(v, list) and v}


def needs_source(cfg) -> bool:
    """The check depends on the public source IP (re-evaluate when it changes)."""
    return location(cfg) is not None or network(cfg, "public") is not None


def processes_for(checks, platform: str | None) -> list[str]:
    """What the app must look for: the processes the checks ask on its platform (all platforms when
    it is not known), sorted, without repeats."""
    out: set[str] = set()
    for check in checks:
        for plat, names in processes(check).items():
            if platform is None or plat == platform:
                out.update(names)
    return sorted(out)[:MAX_REPORTED_PROCESSES]


# --- evaluation --------------------------------------------------------------------------------

_UNKNOWN_WHY = {
    "no_ip": "no se conoce la IP pública del equipo",
    "not_public": "la IP {ip} no es pública",
    "no_database": "no hay base GeoIP cargada",
    "not_found": "la IP {ip} no figura en la base GeoIP",
    "stale": "la IP pública {ip} se vio por última vez hace más de {fresh} min",
}


def _nets(cidrs) -> list:
    out = []
    for text in cidrs:
        try:
            out.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            continue
    return out


def _fresh_minutes() -> int:
    from app.services.posture_service import public_ip_fresh
    return int(public_ip_fresh().total_seconds() // 60)


def _location_failure(rule: dict, source: Source | None) -> str | None:
    country = source.country if source else None
    if not country:
        reason = (source.reason if source else None) or "no_ip"
        why = _UNKNOWN_WHY.get(reason, _UNKNOWN_WHY["no_ip"]).format(ip=source.ip if source else "", fresh=_fresh_minutes())
        return f"Ubicación: sin dato ({why})"
    listed = country in rule["countries"]
    if rule["action"] == "allow" and not listed:
        return f"País {country} (IP {source.ip}) fuera de los permitidos"
    if rule["action"] == "deny" and listed:
        return f"País {country} (IP {source.ip}) bloqueado"
    return None


def _public_failure(rule: dict, source: Source | None) -> str | None:
    if source is not None and source.reason == "stale":
        return "IP pública: sin dato (vieja)"
    try:
        ip = ipaddress.ip_address(source.ip) if source and source.ip else None
    except ValueError:
        ip = None
    if ip is None:
        return "IP pública: sin dato"
    hit = next((n for n in _nets(rule["cidrs"]) if n.version == ip.version and ip in n), None)
    if rule["action"] == "allow" and hit is None:
        return f"IP pública {ip} fuera de los rangos permitidos"
    if rule["action"] == "deny" and hit is not None:
        return f"IP pública {ip} en un rango bloqueado ({hit})"
    return None


def _local_failure(rule: dict, report: dict) -> str | None:
    reported = report.get("local_networks")
    if not isinstance(reported, list):
        return "Redes locales: sin dato (la app no las informa)"
    locals_ = _nets(n for n in reported if isinstance(n, str))
    ranges = _nets(rule["cidrs"])
    if rule["action"] == "allow":
        # Inside a range (a wider network that only overlaps it is not).
        if any(n.version == r.version and n.subnet_of(r) for n in locals_ for r in ranges):
            return None
        listed = f" ({', '.join(str(n) for n in locals_)})" if locals_ else ""
        return f"Ninguna red local{listed} está en los rangos permitidos"
    for n in locals_:  # deny: any overlap
        for r in ranges:
            if n.version == r.version and n.overlaps(r):
                return f"Red local {n} en un rango bloqueado ({r})"
    return None


def _process_failure(cfg, report: dict) -> str | None:
    wanted = processes(cfg)
    if not wanted:
        return None
    platform = report.get("os")
    if not isinstance(platform, str):
        return "Procesos: sin dato (sistema desconocido)"
    names = wanted.get(platform) or []
    if not names:
        return None  # nothing asked on this platform
    running = report.get("processes")
    running = running if isinstance(running, dict) else {}
    unknown = [n for n in names if not isinstance(running.get(n), bool)]
    stopped = [n for n in names if running.get(n) is False]
    if stopped:
        return f"No está corriendo: {', '.join(stopped)}"
    if unknown:
        return f"Procesos: sin dato ({', '.join(unknown)})"
    return None


def failures(cfg, report: dict, source: Source | None) -> list[dict]:
    out = []
    rule = location(cfg)
    if rule:
        message = _location_failure(rule, source)
        if message:
            out.append({"check": "location", "message": message})
    rule = network(cfg, "public")
    if rule:
        message = _public_failure(rule, source)
        if message:
            out.append({"check": "network_public", "message": message})
    rule = network(cfg, "local")
    if rule:
        message = _local_failure(rule, report)
        if message:
            out.append({"check": "network_local", "message": message})
    message = _process_failure(cfg, report)
    if message:
        out.append({"check": "process", "message": message})
    return out


# --- what the app reports ------------------------------------------------------------------------

MAX_LOCAL_NETWORKS = 32


def _net_key(net):
    return (net.version, int(net.network_address), net.prefixlen)


def clean_reported_networks(value, exclude=(), limit: int = MAX_LOCAL_NETWORKS) -> list[str] | None:
    """The report's ``local_networks``: normalized (host bits dropped), without the tunnel's own
    subnets (``exclude``), de-duplicated, sorted (IPv4 first, by address) and capped at ``limit``. Not a
    list: unknown (None). Never raises: a heartbeat is not refused for this."""
    if not isinstance(value, list):
        return None
    nets = set()
    for text in value:
        if not isinstance(text, str) or len(text) > 64:
            continue
        try:
            net = ipaddress.ip_network(text.strip(), strict=False)
        except ValueError:
            continue
        if any(net.version == t.version and net.subnet_of(t) for t in exclude):
            continue
        nets.add(net)
    return [str(n) for n in sorted(nets, key=_net_key)[:limit]]


def clean_reported_processes(value) -> dict[str, bool] | None:
    """The report's ``processes``: ``{"<up to 512 chars>": bool}``, at most 64 entries (the most
    GET /config asks for); anything else is dropped. Never raises."""
    if not isinstance(value, dict):
        return None
    out: dict[str, bool] = {}
    for key in sorted(k for k in value if isinstance(k, str)):
        if len(out) >= MAX_REPORTED_PROCESSES:
            break
        if len(key) <= MAX_PROCESS_LEN and isinstance(value[key], bool):
            out[key] = value[key]
    return out
