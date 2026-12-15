"""
Client API - Dedicated FastAPI application for managed peer sync.
This app runs on a separate port (7771) and only exposes client-facing endpoints.
No web dashboard, no admin routes — just the client sync API.
"""
from fastapi import FastAPI

from app.middleware.rate_limit import RateLimitMiddleware
from app.routers.client import router as client_router
from app.routers.client_events import router as client_events_router
from app.utils import log_redact

log_redact.install()  # hide ?token= in uvicorn logs, whatever started the server

app = FastAPI(
    title="NetLoom Client API",
    description="Dedicated API for managed WireGuard peer synchronization",
    version="0.1.0",
    docs_url=None,  # No docs on client API
    redoc_url=None,
    openapi_url=None,
)

# Same login brute-force protection as the dashboard app (shared per-IP counters).
app.add_middleware(RateLimitMiddleware)

# Only include client-facing routes
app.include_router(client_router)
app.include_router(client_events_router)

from fastapi.responses import JSONResponse
from app.services.wg_service import ApplyError

@app.exception_handler(ApplyError)
async def apply_error_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc), "saved": True, "applied": False})
