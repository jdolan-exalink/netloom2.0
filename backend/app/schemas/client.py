from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional
from pydantic import BaseModel, Field, field_validator


# ── Client Login ──────────────────────────────────────────────

class ClientLoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    device_fingerprint: Optional[str] = None
    os: Optional[str] = None  # Client-reported OS: windows, macos, linux, android, ios
    auth_method: str = "auto"  # "auto", "local", "ad"
    # Optional: the device generated its own key pair and sends only the public half.
    public_key: Optional[str] = Field(None, max_length=64)


class ClientRotateKeyRequest(BaseModel):
    public_key: str = Field(..., min_length=44, max_length=44)


class ClientRefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class ClientLoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    device_id: Optional[int] = None
    requires_registration: bool = True
    approval_status: str = "approved"  # "pending": an admin must approve this device or its new key
    # Session expiry (docs/CLIENT_API.md): when the device needs a new sign-in; null: it does not expire.
    session_expires_at: datetime | None = None


# ── Client Config ─────────────────────────────────────────────

class WireGuardServerConfig(BaseModel):
    public_key: str
    endpoint: str
    listen_port: int = 51820
    # Post-quantum: mixed into the hub tunnel's handshake; only for apps that declared "psk".
    preshared_key: Optional[str] = None


class WireGuardPeerConfig(BaseModel):
    private_key: Optional[str] = None  # None: the device keeps its own (key_source="client")
    address: str
    dns: Optional[str] = None
    persistent_keepalive: int = 25


class WireGuardInterfaceConfig(BaseModel):
    tunnel_address: str
    allowed_ips: list[str]
    dns: Optional[str] = None


class FullConfigResponse(BaseModel):
    revision: int
    server: WireGuardServerConfig
    interface: WireGuardInterfaceConfig
    peer: WireGuardPeerConfig
    metadata: dict = {}
    # Split DNS: domains this device resolves with other servers ([{domain, servers}]). The hub's
    # DNS already applies them; an app may also set them natively (NRPT, resolved).
    dns_routes: list[dict] = []
    approval_status: str = "approved"
    # Device posture: {"status": ok|failing|unknown|None, "quarantined": bool, "failures": [...],
    # "processes": [names or paths the app reports in the heartbeat]}
    posture: dict | None = None
    # Session expiry: true = no access until the person signs in again (POST /login or SSO).
    session_expired: bool = False
    session_expires_at: datetime | None = None


# ── Delta Sync ────────────────────────────────────────────────

class ConfigChange(BaseModel):
    revision: int
    change_type: str
    data: dict = {}


class DeltaConfigResponse(BaseModel):
    current_revision: int
    client_revision: int
    has_changes: bool
    changes: list[ConfigChange] = []


# ── Config Version ────────────────────────────────────────────

class ConfigVersionResponse(BaseModel):
    current_revision: int
    last_updated_at: Optional[datetime] = None
    approval_status: str = "approved"
    session_expired: bool = False


# ── Client Status ─────────────────────────────────────────────

class ClientPosture(BaseModel):
    """The device's own security report (docs/CLIENT_API.md, "Device posture"). A missing or null
    value means "unknown", which fails a requirement that is on."""
    os: Optional[str] = Field(None, pattern="^(windows|macos|linux|android|ios)$")
    os_version: Optional[str] = Field(None, max_length=64)
    disk_encrypted: Optional[bool] = None
    antivirus_enabled: Optional[bool] = None
    antivirus_up_to_date: Optional[bool] = None
    firewall_enabled: Optional[bool] = None
    # To find the device in the MDM/EDR integrations (docs/MDM-EDR.md).
    hostname: Optional[str] = Field(None, max_length=255)
    serial_number: Optional[str] = Field(None, max_length=128)
    # The device's local networks ("192.168.1.23/24" is kept as 192.168.1.0/24), for network-range
    # posture checks. Never refuses the heartbeat: invalid entries are dropped, the rest normalized,
    # de-duplicated, sorted and capped at 32 (the tunnel's own subnets are dropped by the handler).
    # Missing: unknown.
    local_networks: Optional[list] = None
    # Whether each process GET /config's posture.processes asked about is running. Missing: unknown.
    # Entries that are not "<text up to 512>": bool are dropped; at most 64 are kept.
    processes: Optional[dict] = None

    @field_validator("local_networks", mode="before")
    @classmethod
    def _local_networks(cls, v):
        from app.services.posture_requirements import clean_reported_networks
        return clean_reported_networks(v, limit=256)  # the handler drops tunnel subnets, then caps at 32

    @field_validator("processes", mode="before")
    @classmethod
    def _processes(cls, v):
        from app.services.posture_requirements import clean_reported_processes
        return clean_reported_processes(v)


class ClientStatusRequest(BaseModel):
    peer_id: int
    applied_revision: int | None = Field(None, ge=0)
    tunnel_status: str = Field(..., pattern="^(connected|disconnected|connecting)$")
    last_handshake: Optional[datetime] = None
    bytes_sent: Optional[int] = None
    bytes_received: Optional[int] = None
    posture: Optional[ClientPosture] = None
    # What the app can do; "psk": it applies WireGuard preshared keys (docs/POST-QUANTUM.md).
    capabilities: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=16)
