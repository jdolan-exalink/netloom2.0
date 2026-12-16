from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_prefix": "NETLOOM_"}

    # Security
    secret_key: str = "change-me-to-a-random-string"
    admin_password: str = "admin123"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7

    # Server
    host: str = "0.0.0.0"
    port: int = 7777
    debug: bool = False

    # Database
    db_path: str = "./data/netloom.db"
    # Optional SQLAlchemy URL (e.g. postgresql+psycopg://user:pass@host/db). Empty: SQLite at db_path.
    database_url_override: str = Field(default="", validation_alias="NETLOOM_DATABASE_URL")

    # WireGuard
    server_endpoint: str = "vpn.example.com"
    server_port: int = 51820
    subnet: str = "100.169.0.0/16"
    wg_config_path: str = "/etc/wireguard"
    wg_interface: str = "wg0"
    wg_default_keepalive: int = 25
    # wg-quick PostUp/PostDown run as root, so they are set only on the host,
    # never through the API (they used to be editable in server_config).
    wg_post_up: str = ""
    wg_post_down: str = ""

    # Sync
    config_sync_interval: int = 60
    device_registration_required: bool = True

    # TLS/HTTPS
    # NetLoom 2.0: HTTPS is on by default (self-signed cert auto-generated).
    tls_enabled: bool = True
    tls_cert_path: str = "/app/certs/server.crt"
    tls_key_path: str = "/app/certs/server.key"
    tls_host: str = "0.0.0.0"
    tls_port: int = 7776
    http_port: int = 7777
    # NAT traversal: STUN on stun_port and stun_port+1 (UDP), WireGuard-over-TLS relay on relay_port (TCP).
    stun_enabled: bool = True
    stun_port: int = 3478
    relay_enabled: bool = True
    relay_port: int = 7773
    # Clients below this version are asked to update (GET /api/v1/client/settings).
    # Empty: app.version.MIN_CLIENT_VERSION.
    min_client_version: str = ""
    client_api_tls_port: int = 7772  # Client API (HTTPS) — the default client endpoint in 2.0
    # Legacy plain-HTTP client API (NetLoom 1.x clients). Off by default; enable only
    # temporarily while migrating old clients to https://<server>:7772.
    client_api_http_enabled: bool = False
    client_api_port: int = 7771  # Legacy client API port (HTTP), only used if enabled above
    tls_auto_generate: bool = True  # Auto-generate self-signed cert if not exists
    tls_cert_days: int = 3650  # Certificate validity in days (10 years)
    tls_country: str = "US"
    tls_state: str = "California"
    tls_locality: str = "San Francisco"
    tls_organization: str = "NetLoom"
    tls_common_name: str = "netloom.local"
    # Extra Subject Alternative Names (comma-separated hostnames and/or IPs).
    # server_endpoint is always included so clients can validate/pin the cert.
    tls_extra_sans: str = ""

    # Observability
    # Bearer token for Prometheus scraping of GET /metrics. Empty: only an admin session can read it.
    metrics_token: str = ""
    # Optional URL that receives a JSON POST when an alert opens or resolves (best-effort).
    alert_webhook_url: str = ""
    alert_interval: int = 60  # seconds between alert evaluations
    # Per-device traffic history: seconds between samples of the hub WireGuard counters
    peer_metrics_interval: int = Field(default=60, ge=10)
    # Country database (GeoLite2-Country or DB-IP Country Lite, .mmdb) for location posture checks.
    # Never bundled nor downloaded (licenses): see docs/CLIENT_API.md. Empty: <data dir>/geoip-country.mmdb.
    geoip_db_path: str = ""

    # App downloads (docs/DESCARGAS.md): installers served at /descargas, fetched from the
    # client repo's GitHub releases or uploaded by an admin. Files are local to each node.
    client_releases_repo: str = "jdolan-exalink/netloom2.0-client"
    github_token: str = ""  # optional: avoids GitHub's unauthenticated rate limit (60/hour per IP)
    downloads_dir: str = ""  # empty: <data dir>/downloads (next to db_path)
    downloads_max_bytes: int = Field(default=400 * 1024 * 1024, ge=1)
    downloads_min_free_bytes: int = Field(default=500 * 1024 * 1024, ge=0)

    # Automatic daily backups (SQLite only; on PostgreSQL use pg_dump, see docs/BACKUPS.md)
    backup_enabled: bool = True
    backup_schedule_hour: int = Field(default=3, ge=0, le=23)  # local time of the container (TZ)
    backup_keep: int = Field(default=14, ge=1)  # automatic backups kept; manual ones are never rotated

    # HA: seconds between leader-election checks (PostgreSQL active/passive)
    leader_check_interval: int = Field(default=15, ge=1)

    # CORS
    cors_origins: list[str] = ["http://localhost:5173"]

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        return f"sqlite:///{self.db_path}"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def wg_config_file(self) -> str:
        return f"{self.wg_config_path}/{self.wg_interface}.conf"


settings = Settings()
