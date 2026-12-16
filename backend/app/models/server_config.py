from datetime import datetime
from sqlalchemy import DateTime, Integer, String, Text, func
from sqlalchemy.sql.expression import false as sa_false
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ServerConfig(Base):
    __tablename__ = "server_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    interface_name: Mapped[str] = mapped_column(String, unique=True, nullable=False, default="wg0")
    private_key: Mapped[str] = mapped_column(String, nullable=False)
    public_key: Mapped[str] = mapped_column(String, nullable=False)
    listen_port: Mapped[int] = mapped_column(Integer, nullable=False, default=51820)
    address: Mapped[str] = mapped_column(String, nullable=False)  # e.g., 10.50.0.1/24
    dns: Mapped[str | None] = mapped_column(String, nullable=True)
    mtu: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1420)
    post_up: Mapped[str | None] = mapped_column(String, nullable=True)
    post_down: Mapped[str | None] = mapped_column(String, nullable=True)
    endpoint: Mapped[str] = mapped_column(String, nullable=False)  # Public hostname/IP
    firewall_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)  # When False, all traffic is allowed (permissive mode)
    client_retry_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)  # When True, client will retry on connection failure
    last_config_changed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())  # Updated when routes/peers change
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
    # Ports configuration
    admin_port: Mapped[int] = mapped_column(Integer, nullable=False, default=7777)
    api_http_port: Mapped[int] = mapped_column(Integer, nullable=False, default=7771)
    api_https_port: Mapped[int] = mapped_column(Integer, nullable=False, default=7772)
    api_http_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)  # legacy 7771, insecure
    mesh_enabled: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")  # P2P between devices
    # New devices and new keys at login wait for an admin (docs/CLIENT_API.md, approval_status).
    device_approval_required: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    # Device posture (docs/CLIENT_API.md, "Device posture"): "warn" marks and alerts, "enforce"
    # quarantines people's devices that fail (only remediation networks).
    posture_mode: Mapped[str] = mapped_column(String, nullable=False, default="warn", server_default="warn")
    posture_disk_encryption: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    posture_antivirus: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    posture_firewall: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    posture_min_os: Mapped[str | None] = mapped_column(String, nullable=True)  # JSON {"windows": "10.0.19045"}
    # At least one MDM/EDR integration says the device is compliant (docs/MDM-EDR.md).
    posture_managed: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    # Session expiry (docs/CLIENT_API.md, "Session expiry"): people's devices lose access this many
    # days after the last sign-in from them. NULL: off.
    session_expiry_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vpn_domain: Mapped[str | None] = mapped_column(String, nullable=True)
    # Internal DNS on the hub's tunnel address: <device>.<vpn_domain> plus dns_records; the rest is forwarded.
    dns_enabled: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    dns_upstream: Mapped[str | None] = mapped_column(String, nullable=True)  # "1.1.1.1, 9.9.9.9"; empty = host resolver
    # Internet gateway: full-tunnel traffic leaves through this peer instead of the hub.
    exit_peer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Single sign-on (OpenID Connect) for the dashboard; matches existing administrators by email.
    oidc_enabled: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    oidc_issuer: Mapped[str | None] = mapped_column(String, nullable=True)
    oidc_client_id: Mapped[str | None] = mapped_column(String, nullable=True)
    oidc_client_secret: Mapped[str | None] = mapped_column(String, nullable=True)  # encrypted
    oidc_button_label: Mapped[str | None] = mapped_column(String, nullable=True)
    # The panel's callback URL registered at the provider, saved with the SSO settings: the client
    # API (7772) does not know the panel's address and the app's SSO goes through it.
    oidc_redirect_uri: Mapped[str | None] = mapped_column(String, nullable=True)
    # People unknown to NetLoom whose email domain an organization owns become VPN users at their
    # first SSO sign-in from the app.
    oidc_client_autoprovision: Mapped[bool] = mapped_column(nullable=False, default=True, server_default="1")
    # Outgoing email (invitations). Optional: without a host the panel shows the link to copy.
    smtp_host: Mapped[str | None] = mapped_column(String, nullable=True)
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, default=587, server_default="587")
    smtp_tls: Mapped[str] = mapped_column(String, nullable=False, default="starttls", server_default="starttls")  # starttls | tls | none
    smtp_username: Mapped[str | None] = mapped_column(String, nullable=True)
    smtp_password: Mapped[str | None] = mapped_column(String, nullable=True)  # encrypted (secret_box.SMTP)
    smtp_from: Mapped[str | None] = mapped_column(String, nullable=True)
    # Public address of the panel (https://vpn.example.com) for links in emails; empty: the
    # address the admin is using.
    public_url: Mapped[str | None] = mapped_column(String, nullable=True)
    mfa_required: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    # Flow logs (docs/FLOW-LOGS.md): connections opened by devices, from conntrack on the hub. Off by default.
    flow_logs_enabled: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="0")
    flow_logs_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7, server_default="7")
    # Active Directory Configuration
    ad_enabled: Mapped[bool] = mapped_column(nullable=False, default=False)
    ad_server: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_server_backup: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_base_dn: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_bind_dn: Mapped[str | None] = mapped_column(String, nullable=True)  # Format: DOMAIN\username
    ad_bind_password: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_user_filter: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_group_filter: Mapped[str | None] = mapped_column(String, nullable=True)
    ad_use_ssl: Mapped[bool] = mapped_column(nullable=False, default=True)
    ad_require_membership: Mapped[bool] = mapped_column(nullable=False, default=True)
    # Directory sync with AD (docs/superpowers/specs/2026-12-15-sync-directorio-design.md)
    ad_sync_enabled: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=sa_false())
    ad_sync_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default="60")
    ad_sync_last_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ad_sync_last_result: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON SyncResult
