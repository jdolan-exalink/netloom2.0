import time
from collections import defaultdict
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# In-memory rate limiter: after MAX_ATTEMPTS in WINDOW_SECONDS, block IP for BLOCK_DURATION_SECONDS
_attempts: dict[str, list[float]] = defaultdict(list)
_blocked: dict[str, float] = {}  # ip -> blocked_until timestamp
_lock = Lock()

MAX_ATTEMPTS = 10
WINDOW_SECONDS = 60
BLOCK_DURATION_SECONDS = 600  # 10 minutes

# /sso/start: anyone may call it and each call stores a row for 10 minutes.
_RATE_LIMITED_PATHS = {"/api/auth/login", "/api/v1/client/login", "/api/v1/client/enroll", "/api/v1/client/sso/start"}
# Public invitation endpoints: their own bucket per IP ("invite:<ip>"), so a whole office opening
# the same link never locks the panel login. Every accept (POST) counts; a read (GET) counts only
# when the token is unknown or dead (404/410), the guessing signal.
_INVITE_PREFIX = "/api/auth/invitations/"


def _rate_limited(request: Request) -> bool:
    return request.url.path in _RATE_LIMITED_PATHS and request.method == "POST"


def _is_invite(request: Request) -> bool:
    return request.url.path.startswith(_INVITE_PREFIX)


def _too_many(key: str, now: float) -> bool:
    """Call with _lock held: is ``key`` blocked right now (clearing an expired block)?"""
    blocked_until = _blocked.get(key)
    if blocked_until:
        if now < blocked_until:
            return True
        del _blocked[key]
        _attempts[key] = []
    return False


def _count(key: str, now: float) -> bool:
    """Call with _lock held: record one attempt; True when it went over the limit (now blocked)."""
    _attempts[key] = [t for t in _attempts[key] if now - t < WINDOW_SECONDS]
    if len(_attempts[key]) >= MAX_ATTEMPTS:
        _blocked[key] = now + BLOCK_DURATION_SECONDS
        return True
    _attempts[key].append(now)
    return False


_TOO_MANY_INVITES = {"detail": "Too many attempts. Try again in 10 minutes."}


async def _limit_invitations(request: Request, call_next):
    key = "invite:" + (request.client.host if request.client else "unknown")
    now = time.time()
    with _lock:
        if _too_many(key, now):
            return JSONResponse(status_code=429, content=_TOO_MANY_INVITES)
        if request.method == "POST" and _count(key, now):
            return JSONResponse(status_code=429, content=_TOO_MANY_INVITES)
    response = await call_next(request)
    if request.method != "POST" and response.status_code in (404, 410):
        with _lock:  # the attempt already happened: record it, and block once at the limit
            _attempts[key] = [t for t in _attempts[key] if now - t < WINDOW_SECONDS]
            _attempts[key].append(now)
            if len(_attempts[key]) >= MAX_ATTEMPTS:
                _blocked[key] = now + BLOCK_DURATION_SECONDS
    return response


def _is_api_token_request(request: Request) -> bool:
    auth = request.headers.get("authorization") or ""
    scheme, _, value = auth.partition(" ")
    return scheme.lower() == "bearer" and value.strip().startswith("nlt_")


async def _limit_api_token_failures(request: Request, call_next):
    """Requests with a personal API token: too many rejected tokens from one IP block that IP.

    Tokens are high-entropy, but this keeps the bearer check from being a free guessing oracle.
    Only failures (401) count; a script making many valid calls is never throttled.
    """
    key = "api-token:" + (request.client.host if request.client else "unknown")
    now = time.time()
    with _lock:
        blocked_until = _blocked.get(key)
        if blocked_until:
            if now < blocked_until:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many invalid API tokens. Try again in 10 minutes."},
                )
            del _blocked[key]
            _attempts[key] = []

    response = await call_next(request)
    if response.status_code == 401:
        with _lock:
            _attempts[key] = [t for t in _attempts[key] if now - t < WINDOW_SECONDS]
            _attempts[key].append(now)
            if len(_attempts[key]) >= MAX_ATTEMPTS:
                _blocked[key] = now + BLOCK_DURATION_SECONDS
    return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if _is_invite(request):
            return await _limit_invitations(request, call_next)
        if (
            request.url.path.startswith("/api/")
            and not _rate_limited(request)
            and _is_api_token_request(request)
        ):
            return await _limit_api_token_failures(request, call_next)
        if _rate_limited(request):
            client_ip = request.client.host if request.client else "unknown"
            now = time.time()

            with _lock:
                # Check active block
                blocked_until = _blocked.get(client_ip)
                if blocked_until:
                    if now < blocked_until:
                        return JSONResponse(
                            status_code=429,
                            content={"detail": "Too many login attempts. Try again in 10 minutes."},
                        )
                    else:
                        del _blocked[client_ip]
                        _attempts[client_ip] = []

                # Slide the window
                _attempts[client_ip] = [t for t in _attempts[client_ip] if now - t < WINDOW_SECONDS]

                if len(_attempts[client_ip]) >= MAX_ATTEMPTS:
                    _blocked[client_ip] = now + BLOCK_DURATION_SECONDS
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "Too many login attempts. Try again in 10 minutes."},
                    )

                _attempts[client_ip].append(now)

        return await call_next(request)
