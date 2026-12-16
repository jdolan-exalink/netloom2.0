import secrets

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.services import api_token_service

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"
# Cookies that carry a dashboard session: while any is present, the request is cookie-authenticated.
SESSION_COOKIES = ("netloom_token", "netloom_refresh")


def is_api_token_request(request: Request) -> bool:
    """Authenticated only by a personal API token: no session cookie, so nothing a browser sends by itself.

    CSRF exists because browsers attach cookies automatically; an Authorization header is never
    attached cross-site, so such requests need no double-submit token.
    """
    if any(request.cookies.get(name) for name in SESSION_COOKIES):
        return False
    return api_token_service.bearer_from_header(request.headers.get("authorization")) is not None


class CSRFMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Only check CSRF on mutating API endpoints that use cookie auth
        if request.method not in SAFE_METHODS and request.url.path.startswith("/api/"):
            # Skip CSRF check on login (no session cookie yet), health, and client API
            skip_paths = {"/api/auth/login", "/api/system/health"}
            # SCIM: bearer token only, no cookies. Invitations: public, no session yet (like /login);
            # the token in the link is the secret.
            skip_prefixes = ("/api/v1/client", "/api/scim/", "/api/v1/device-compliance", "/api/auth/invitations/")
            # The app's SSO code form: a plain HTML form, guarded by a SameSite=Strict cookie of
            # the browser that signed in plus the code (routers/auth.py, oidc_client_confirm).
            sso_confirm = request.url.path.startswith("/api/auth/oidc/client/") and request.url.path.endswith("/confirm")
            if (
                request.url.path not in skip_paths
                and not sso_confirm
                and not request.url.path.startswith(skip_prefixes)
                and not is_api_token_request(request)
            ):
                cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
                header_token = request.headers.get(CSRF_HEADER_NAME)

                if not cookie_token or not header_token:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF token missing"},
                    )
                if not secrets.compare_digest(cookie_token, header_token):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF token mismatch"},
                    )

        return await call_next(request)
