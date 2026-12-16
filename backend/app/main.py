from app.version import VERSION
from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.leader import LeaderElection, bootstrap_lock
from app.services import ad_service, config_service
from app.services.auth_service import insecure_secret_reason, lock_blank_ad_passwords
from app.middleware.csrf import CSRFMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.routers.topology import router as topology_router
from app.routers.access import router as access_router
from app.routers.enrollment import router as enrollment_router
from app.routers.gateways import router as gateways_router
from app.routers.api_tokens import router as api_tokens_router
from app.routers.sso import router as sso_router
from app.routers.posture import router as posture_router
from app.routers.session_expiry import router as session_expiry_router
from app.routers.posture_checks import router as posture_checks_router
from app.routers.device_integrations import push_router as device_compliance_router
from app.routers.device_integrations import router as device_integrations_router
from app.routers import audit, auth, connection_logs, flow_logs, dashboard, groups, networks, onboarding, peers, policies, speedtest, system, users, version
from app.routers.devices import router as devices_router
from app.routers.client import router as client_router
from app.routers import scim as scim_router
from app.routers.scim_admin import router as scim_admin_router
from app.routers.client_events import router as client_events_router
from app.utils import log_redact
from app.routers.ip_groups import router as ip_groups_router
from app.routers.routes import router as routes_router
from app.routers.router_targets import router as router_targets_router, sync_router
from app.routers.alerts import router as alerts_router
from app.routers.metrics import router as metrics_router
from app.routers.setup import router as setup_router
from app.routers.overlays import router as overlays_router
from app.routers.organizations import router as organizations_router
from app.routers.invitations import router as invitations_router, public_router as invitations_public_router
from app.routers.smtp import router as smtp_router
from app.routers.event_export import router as event_export_router
from app.routers.downloads import router as downloads_router, public_router as downloads_public_router
from app.services.auth_service import create_admin_user, create_server_config


# Active/passive HA on PostgreSQL: only the node holding the advisory lock runs the loops below
# (they apply WireGuard/iptables/router changes). On SQLite this is always True.
leader = LeaderElection(engine)


async def is_leader() -> bool:
    return await asyncio.to_thread(leader.is_leader)


async def watch_routes():
    from app.services.route_service import reconcile_routes
    from app.services.connection_log_service import log_connection
    def check():
        with SessionLocal() as db:
            try:
                result = reconcile_routes(db)
                if result["changes"]:
                    log_connection(db, "routes_reconciled", "Rutas reparadas automáticamente", details={"changes": result["changes"]})
            except Exception:
                logging.getLogger(__name__).exception("Automatic route reconciliation failed")
    while True:
        await asyncio.sleep(max(15, settings.config_sync_interval))
        if await is_leader():
            await asyncio.to_thread(check)


async def watch_routers():
    """Push new routes to routers that have automatic sync enabled."""
    from app.services.routers.service import auto_sync_tick
    while True:
        await asyncio.sleep(max(30, settings.config_sync_interval))
        if await is_leader():
            await asyncio.to_thread(auto_sync_tick, SessionLocal)


async def watch_alerts():
    """Evaluate the alert rules periodically (open new alerts, resolve the ones that cleared)."""
    from app.services import alert_service

    def tick():
        from app.services import posture_service

        with SessionLocal() as db:
            try:
                # Public IPs from the WireGuard endpoints and the GeoIP file: re-evaluate what moved.
                posture_service.track_sources(db)
            except Exception:
                db.rollback()
                logging.getLogger(__name__).exception("Posture source tracking failed")
            try:
                posture_service.sweep(db)  # stale reports become "unknown" before alerts look
            except Exception:
                logging.getLogger(__name__).exception("Posture sweep failed")
            try:
                from app.services import session_expiry_service
                session_expiry_service.refresh(db)  # device sessions whose period ran out lose access
            except Exception:
                db.rollback()
                logging.getLogger(__name__).exception("Session expiry check failed")
            try:
                from app.services import failover_service
                failover_service.run_once(db)  # route failover first: the alert then shows it
            except Exception:
                logging.getLogger(__name__).exception("Route failover failed")
            try:
                from app.services import directory_sync_service
                directory_sync_service.run_if_due(db)  # AD sync on its own interval (docs: sync-directorio)
            except Exception:
                logging.getLogger(__name__).exception("Directory sync failed")
            try:
                alert_service.run_once(db)
            except Exception:
                logging.getLogger(__name__).exception("Alert evaluation failed")
    while True:
        await asyncio.sleep(max(15, settings.alert_interval))
        if await is_leader():
            await asyncio.to_thread(tick)


async def watch_mdm():
    """MDM/EDR syncs (docs/MDM-EDR.md) in their own loop: a slow tenant never delays failover or alerts."""
    from app.services import mdm_service

    def tick():
        with SessionLocal() as db:
            try:
                mdm_service.run_if_due(db)
            except Exception:
                db.rollback()
                logging.getLogger(__name__).exception("MDM/EDR sync failed")
    while True:
        await asyncio.sleep(60)
        if await is_leader():
            await asyncio.to_thread(tick)


async def watch_event_export():
    """SIEM export (docs/SIEM.md): drain the outbox in batches, on the leader only."""
    from app.services import event_export_service

    def tick():
        with SessionLocal() as db:
            try:
                event_export_service.run_once(db)
            except Exception:
                db.rollback()
                logging.getLogger(__name__).exception("Event export failed")
    while True:
        await asyncio.sleep(event_export_service.INTERVAL)
        if await is_leader():
            await asyncio.to_thread(tick)


async def watch_domains(interval: float = 30.0):
    """Domain destinations of resources (docs/DESTINOS-DOMINIO.md): resolve the due names on the
    leader, every `interval` seconds or right away when "resolve now" or a new domain wakes it."""
    from app.services import domain_service

    def tick():
        with SessionLocal() as db:
            try:
                domain_service.run_due(db)
            except Exception:
                db.rollback()
                logging.getLogger(__name__).exception("Domain resolution failed")
    step = min(1.0, interval)
    while True:
        waited = 0.0
        while waited < interval and not domain_service.wake.is_set():
            await asyncio.sleep(step)
            waited += step
        domain_service.wake.clear()
        if await is_leader():
            await asyncio.to_thread(tick)


async def watch_flows():
    """Flow logs (docs/FLOW-LOGS.md): conntrack events → flow_logs, on the leader while enabled."""
    from app.services import flow_log_service
    await flow_log_service.run_collector(SessionLocal, is_leader)


async def watch_peer_metrics():
    """Per-device traffic and connection history: sample the hub WireGuard counters (leader only).
    A passive node forgets its counter baselines: the other hub has its own counters."""
    import time

    from app.services import peer_metrics_service

    while True:
        # On wall-clock multiples of the interval, so samples line up with the chart's buckets.
        await asyncio.sleep(peer_metrics_service.seconds_to_next_tick(time.time(), peer_metrics_service.interval()))
        if await is_leader():
            await asyncio.to_thread(peer_metrics_service.run_tick, SessionLocal)
        else:
            peer_metrics_service.SAMPLER.reset()


async def watch_leader():
    """Keep the leader election fresh (and /api/system/health's `leader` accurate) even when no
    loop asked recently: on PostgreSQL a passive node takes over within this interval."""
    while True:
        await is_leader()
        await asyncio.sleep(max(1, settings.leader_check_interval))


async def watch_backups():
    """Automatic daily SQLite backup (leader only; skipped on PostgreSQL: use pg_dump)."""
    import time

    from app.services import backup_service

    await asyncio.to_thread(backup_service.mark_scheduler_started)
    while True:
        await asyncio.sleep(60)
        try:
            if backup_service.auto_backup_due(time.time()) and await is_leader():
                await asyncio.to_thread(backup_service.run_auto_backup)
        except Exception:
            logging.getLogger(__name__).exception("Automatic backup scheduler failed")


def _ensure_overlays_up() -> None:
    """Extra VPN overlays (wg1, ...): bring enabled ones up, like the entrypoint does for wg0.

    The entrypoint's apply_config already does it; this covers restarts of the app alone
    and teaches this process which interfaces to read live status from. Never blocks startup.
    """
    from app.services import overlay_service
    with SessionLocal() as db:
        try:
            overlays = overlay_service.list_overlays(db)
            overlay_service._remember_interfaces(overlays)
            if not overlays or not leader.is_leader():
                return
            for overlay in overlays:
                if overlay.enabled and not overlay_service.interface_up(overlay.interface_name):
                    overlay_service.apply_overlay(db, overlay)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("Could not bring the VPN overlays up")


@asynccontextmanager
async def lifespan(app: FastAPI):
    reason = insecure_secret_reason(settings.secret_key)
    if reason:
        # Anyone who knows the secret can forge an admin session: refuse to start.
        raise RuntimeError(f"{reason}. Generate one with: openssl rand -hex 32")

    # Seed defaults if not present
    db = SessionLocal()
    try:
        with bootstrap_lock(engine):  # HA: another node may be seeding the same database right now
            create_admin_user(db)
            create_server_config(db)
        config_service.warn_about_database_hooks(db)
        lock_blank_ad_passwords(db)
        ad_service.upgrade_stored_bind_password(db)
    finally:
        db.close()
    await asyncio.to_thread(_ensure_overlays_up)

    watchers = [asyncio.create_task(w()) for w in (watch_leader, watch_routes, watch_routers, watch_alerts, watch_backups, watch_flows, watch_mdm,
                                                         watch_peer_metrics, watch_event_export, watch_domains)]
    try:
        yield
    finally:
        for watcher in watchers:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
        await asyncio.to_thread(leader.release)


log_redact.install()  # hide ?token= in uvicorn logs, whatever started the server

app = FastAPI(
    title="NetLoom",
    description="Open-source WireGuard control plane",
    version=VERSION,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

from app.services.wg_service import ApplyError


@app.exception_handler(ApplyError)
async def apply_error_handler(request: Request, exc: ApplyError):
    return JSONResponse(status_code=503, content={"detail": str(exc), "saved": True, "applied": False})

# Middleware (order matters: outermost first)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(CSRFMiddleware)

# API routers
app.include_router(auth.router)
app.include_router(onboarding.router)
app.include_router(dashboard.router)
app.include_router(peers.router)
app.include_router(networks.router)
app.include_router(overlays_router)
app.include_router(routes_router)
app.include_router(router_targets_router)
app.include_router(sync_router)
app.include_router(groups.router)
app.include_router(policies.router)
app.include_router(ip_groups_router)
app.include_router(speedtest.router)
app.include_router(system.router)
app.include_router(audit.router)
app.include_router(users.router)
app.include_router(devices_router)
app.include_router(client_router)
app.include_router(scim_router.router)
app.include_router(scim_admin_router)
scim_router.install_handlers(app)
app.include_router(client_events_router)
app.include_router(connection_logs.router)
app.include_router(flow_logs.router)
app.include_router(flow_logs.settings_router)
app.include_router(version.router)
app.include_router(topology_router)
app.include_router(access_router)
app.include_router(enrollment_router)
app.include_router(gateways_router)
app.include_router(alerts_router)
app.include_router(setup_router)
app.include_router(metrics_router)
app.include_router(api_tokens_router)
app.include_router(sso_router)
app.include_router(posture_router)
app.include_router(session_expiry_router)
app.include_router(posture_checks_router)
app.include_router(device_integrations_router)
app.include_router(device_compliance_router)
app.include_router(organizations_router)
app.include_router(invitations_router)
app.include_router(invitations_public_router)
app.include_router(smtp_router)
app.include_router(event_export_router)
app.include_router(downloads_router)
app.include_router(downloads_public_router)

# Serve built React SPA (production)
_static_dir = Path(__file__).parent.parent / "static"
if _static_dir.exists():
    # Serve static assets (JS, CSS, etc.)
    app.mount("/assets", StaticFiles(directory=str(_static_dir / "assets")), name="assets")

    # SPA fallback: serve index.html for all non-API routes
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """Serve the React SPA for all non-API routes.

        index.html is the only file that references the hashed bundle, so it must never be
        cached: a stale copy would keep the browser pinned to an old build after a deploy.
        """
        return FileResponse(
            str(_static_dir / "index.html"),
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )
