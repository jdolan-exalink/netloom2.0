"""Dashboard roles.

* admin: everything.
* operator: reads everything; changes devices, enrollment keys, router sync and alerts.
* viewer: reads everything; changes nothing (except their own password, MFA and API tokens).

Only users with is_admin reach the dashboard at all; the role narrows what they may do.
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


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p if p.endswith("/") else p + "/") or path == p
               for p in prefixes)


def allowed(role: str | None, method: str, path: str) -> bool:
    role = role if role in ROLES else "viewer"  # unknown roles get the least
    if role == "admin" or method.upper() in READ:
        return True
    if _under(path, SELF_SERVICE):
        return True
    return role == "operator" and _under(path, OPERATOR_WRITES)
