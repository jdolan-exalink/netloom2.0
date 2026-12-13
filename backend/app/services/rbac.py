"""Dashboard roles.

* admin: everything.
* operator: reads everything; changes devices, enrollment keys, router sync and alerts.
* viewer: reads everything; changes nothing (except their own password, MFA and API tokens).

Only users with is_admin reach the dashboard at all; the role narrows what they may do.

Multitenancy (docs/MULTITENANT.md): the role applies inside the user's organization.
Global (system-wide) pages are for superadmins only, whatever their role says.
"""
from __future__ import annotations

ROLES = ("admin", "operator", "viewer")
READ = {"GET", "HEAD", "OPTIONS"}

# Writes an operator may make (path prefixes under /api).
OPERATOR_WRITES = (
    "/api/peers", "/api/devices", "/api/enrollment-keys", "/api/sync", "/api/router-targets",
    "/api/speedtest", "/api/alerts",
)
# Writes about one's own account, allowed for every role.
SELF_SERVICE = ("/api/auth/", "/api/tokens")


# Global administration: only superadmins, for every method (reads included).
SYSTEM_ANY = (
    "/api/system", "/api/organizations", "/api/routes", "/api/policies/firewall-rules", "/metrics",
)
# Global settings an organization admin may read but not change.
SYSTEM_WRITES = ("/api/overlays", "/api/gateways/exit")
SYSTEM_WRITES_EXACT = ("/api/dns",)


def is_system_path(method: str, path: str) -> bool:
    if _under(path, SYSTEM_ANY):
        return True
    if method.upper() in READ:
        return False
    return _under(path, SYSTEM_WRITES) or path.rstrip("/") in SYSTEM_WRITES_EXACT


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p if p.endswith("/") else p + "/") or path == p
               for p in prefixes)


def allowed(role: str | None, method: str, path: str, superadmin: bool = True) -> bool:
    if not superadmin and is_system_path(method, path):
        return False
    role = role if role in ROLES else "viewer"  # unknown roles get the least
    if role == "admin" or method.upper() in READ:
        return True
    if _under(path, SELF_SERVICE):
        return True
    return role == "operator" and _under(path, OPERATOR_WRITES)
