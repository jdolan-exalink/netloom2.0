"""
Process launcher for NetLoom: starts the dashboard and the client API servers.

NetLoom 2.0 defaults:
  * Client API on HTTPS 7772 with an auto-generated self-signed certificate.
  * Legacy client API on HTTP 7771 is OFF unless NETLOOM_CLIENT_API_HTTP_ENABLED=true.
  * Dashboard on HTTP 7777 and, when TLS is enabled, HTTPS 7776.

Usage (inside the container): ``python -m app.serve``
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from app.config import Settings, settings

LOGGING_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "default": {"format": "%(asctime)s %(levelname)-8s %(name)s: %(message)s"},
    },
    "handlers": {
        "default": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "stream": "ext://sys.stdout",
            "filters": ["redact_tokens"],
        },
    },
    # WebSocket clients may pass the access token as ?token=: never write it to the logs.
    "filters": {"redact_tokens": {"()": "app.utils.log_redact.RedactTokens"}},
    "root": {"handlers": ["default"], "level": "INFO"},
}


@dataclass(frozen=True)
class ServerSpec:
    name: str
    app: str
    host: str
    port: int
    tls: bool


def tls_sans(cfg: Settings) -> list[str]:
    """SANs for the self-signed cert: the public endpoint plus any configured extras."""
    extras = [s.strip() for s in (cfg.tls_extra_sans or "").split(",") if s.strip()]
    return [cfg.server_endpoint, *extras]


def build_server_specs(cfg: Settings) -> list[ServerSpec]:
    """Decide which listeners to start from settings. Pure function (unit-tested)."""
    specs: list[ServerSpec] = []
    specs.append(ServerSpec("Dashboard HTTP", "app.main:app", cfg.host, cfg.http_port, False))
    if cfg.tls_enabled:
        specs.append(ServerSpec("Dashboard HTTPS", "app.main:app", cfg.tls_host, cfg.tls_port, True))
    # The legacy HTTP API (7771) is started/stopped at runtime by app.legacy_http.
    if not cfg.tls_enabled and not cfg.client_api_http_enabled:
        raise RuntimeError(
            "No client API listener configured: enable TLS (NETLOOM_TLS_ENABLED=true, "
            "recommended) or the legacy HTTP API (NETLOOM_CLIENT_API_HTTP_ENABLED=true)."
        )
    return specs


def legacy_http_wanted(cfg: Settings, db_flag: bool) -> bool:
    """7771 is on if forced by NETLOOM_CLIENT_API_HTTP_ENABLED or switched on in Ajustes."""
    return bool(cfg.client_api_http_enabled or db_flag)


def client_ports(cfg: Settings, db_http: int | None, db_https: int | None) -> tuple[int, int]:
    """Ports set in Ajustes win over the .env defaults."""
    return (db_http or cfg.client_api_port, db_https or cfg.client_api_tls_port)


def _db_client_settings() -> tuple[bool, int | None, int | None]:
    """(legacy http enabled, http port, https port) from server_config; safe defaults on any error."""
    try:
        from app.database import SessionLocal
        from app.models.server_config import ServerConfig

        db = SessionLocal()
        try:
            row = db.query(ServerConfig).first()
            if not row:
                return False, None, None
            return bool(row.api_http_enabled), row.api_http_port, row.api_https_port
        finally:
            db.close()
    except Exception:  # noqa: BLE001 — never block startup on this
        return False, None, None


def ensure_tls_material(cfg: Settings) -> None:
    from app.utils.tls_cert_generator import ensure_certificates_exist

    if not cfg.tls_auto_generate:
        print("==> TLS auto-generation disabled, using existing certificates")
        return
    ensure_certificates_exist(
        cert_path=cfg.tls_cert_path,
        key_path=cfg.tls_key_path,
        country=cfg.tls_country,
        state=cfg.tls_state,
        locality=cfg.tls_locality,
        organization=cfg.tls_organization,
        common_name=cfg.tls_common_name,
        days_valid=cfg.tls_cert_days,
        extra_sans=tls_sans(cfg),
    )


def _wg_listen_port() -> int:
    try:
        from app.database import SessionLocal
        from app.models.server_config import ServerConfig

        db = SessionLocal()
        try:
            row = db.query(ServerConfig).first()
            return int(row.listen_port) if row and row.listen_port else 51820
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        return 51820


def start_nat_services(cfg: Settings) -> None:
    """STUN (UDP) and the WireGuard-over-TLS relay. Failures only disable that helper."""
    from app import nat

    from app import dns

    dns.AUTOSTART = True
    dns.start_from_db()
    if cfg.stun_enabled:
        nat.start_stun(cfg.stun_port)
    if cfg.relay_enabled and cfg.tls_enabled:
        try:
            nat.start_relay(cfg.relay_port, _wg_listen_port(), cfg.tls_cert_path, cfg.tls_key_path)
        except Exception as e:  # noqa: BLE001
            print(f"==> WireGuard relay unavailable: {e}")


def main() -> None:
    import uvicorn

    specs = build_server_specs(settings)
    if settings.tls_enabled:
        ensure_tls_material(settings)

    servers = []
    for spec in specs:
        kwargs = {}
        if spec.tls:
            kwargs = {"ssl_keyfile": settings.tls_key_path, "ssl_certfile": settings.tls_cert_path}
        config = uvicorn.Config(
            spec.app, host=spec.host, port=spec.port, workers=1, loop="asyncio",
            log_config=LOGGING_CONFIG, **kwargs,
        )
        scheme = "https" if spec.tls else "http"
        print(f"==> Starting {spec.name} on {scheme}://{spec.host}:{spec.port}")
        servers.append(uvicorn.Server(config))

    from app.legacy_http import https_listener, listener

    db_http_on, db_http_port, db_https_port = _db_client_settings()
    http_port, https_port = client_ports(settings, db_http_port, db_https_port)
    if settings.tls_enabled:
        https_listener.configure(settings.tls_host, https_port)
        https_listener.set_enabled(True)
    listener.configure(settings.host, http_port)
    if legacy_http_wanted(settings, db_http_on):
        listener.set_enabled(True)
    else:
        print(f"==> Legacy client API HTTP port {http_port} is disabled")

    start_nat_services(settings)

    # Run all but the last server in background threads; the last one owns the main thread.
    for server in servers[:-1]:
        threading.Thread(target=server.run, daemon=True).start()
    servers[-1].run()


if __name__ == "__main__":
    main()
