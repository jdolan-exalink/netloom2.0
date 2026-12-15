from pydantic import BaseModel, field_validator, model_validator

from app.utils.ip_utils import is_valid_cidr


HOST_ONLY_HOOKS = (
    "PostUp/PostDown se configuran solo en el servidor, con NETLOOM_WG_POST_UP y NETLOOM_WG_POST_DOWN"
)


def _single_line(value: str) -> str:
    if any(ch in value for ch in "\r\n\x00"):
        raise ValueError("No puede tener saltos de línea")
    return value


class ServerConfigResponse(BaseModel):
    id: int
    interface_name: str
    public_key: str
    listen_port: int
    address: str
    dns: str | None
    mtu: int | None
    post_up: str | None
    post_down: str | None
    endpoint: str
    client_retry_enabled: bool = False
    admin_port: int = 7777
    api_http_port: int = 7771
    api_https_port: int = 7772
    api_http_enabled: bool = False
    mesh_enabled: bool = False
    device_approval_required: bool = False
    vpn_domain: str | None = None

    model_config = {"from_attributes": True}

    @field_validator("post_up", "post_down", mode="before")
    @classmethod
    def hooks_from_host(cls, value, info):
        # Report what wg-quick really runs: the host settings, not the old DB column.
        from app.config import settings
        hook = settings.wg_post_up if info.field_name == "post_up" else settings.wg_post_down
        return hook.strip() or None


class ServerConfigUpdate(BaseModel):
    address: str | None = None
    listen_port: int | None = None
    dns: str | None = None
    mtu: int | None = None
    post_up: str | None = None
    post_down: str | None = None
    endpoint: str | None = None
    client_retry_enabled: bool | None = None
    admin_port: int | None = None
    api_http_port: int | None = None
    api_https_port: int | None = None
    api_http_enabled: bool | None = None
    mesh_enabled: bool | None = None
    device_approval_required: bool | None = None
    vpn_domain: str | None = None

    @field_validator("api_http_port", "api_https_port")
    @classmethod
    def validate_client_port(cls, value: int | None) -> int | None:
        if value is None:
            return value
        if not 1 <= value <= 65535:
            raise ValueError("El puerto tiene que estar entre 1 y 65535")
        if value in (7776, 7777, 51820):
            raise ValueError("Ese puerto ya lo usa el panel o WireGuard")
        return value

    @model_validator(mode="after")
    def ports_differ(self):
        if self.api_http_port is not None and self.api_http_port == self.api_https_port:
            raise ValueError("Los puertos HTTP y HTTPS de la API tienen que ser distintos")
        return self

    @field_validator("address")
    @classmethod
    def validate_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Address cannot be empty")
        if not is_valid_cidr(value):
            raise ValueError("Address must be a valid CIDR")
        return value

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Endpoint cannot be empty")
        return _single_line(value)

    @field_validator("post_up", "post_down")
    @classmethod
    def hooks_are_host_only(cls, value: str | None) -> None:
        if value is not None and value.strip():
            raise ValueError(HOST_ONLY_HOOKS)
        return None

    @field_validator("dns", "vpn_domain")
    @classmethod
    def normalise_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = _single_line(value.strip())
        return value or None


class RegenerateKeyResponse(BaseModel):
    public_key: str
    message: str


class HealthResponse(BaseModel):
    status: str
    db: str
    wg_interface: str
    tunnel_count: int
    uptime_seconds: int
    is_initialized: bool = True
    # HA: True on the node holding the leader lock (always True on SQLite)
    leader: bool = True

    model_config = {"from_attributes": True}


class BackupResponse(BaseModel):
    message: str
    path: str


class FirewallStatusResponse(BaseModel):
    firewall_enabled: bool


class FirewallStatusUpdate(BaseModel):
    firewall_enabled: bool


class SystemMetricsResponse(BaseModel):
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    cpu_percent: float
    cpu_count: int
    disk_percent: float
    disk_used_gb: float
    disk_total_gb: float


class TLSConfigResponse(BaseModel):
    tls_enabled: bool
    tls_cert_path: str
    tls_key_path: str
    tls_host: str
    tls_port: int
    http_port: int
    tls_auto_generate: bool
    tls_cert_days: int
    tls_country: str
    tls_state: str
    tls_locality: str
    tls_organization: str
    tls_common_name: str
    cert_exists: bool
    key_exists: bool

    model_config = {"from_attributes": False}


class TLSConfigUpdate(BaseModel):
    tls_enabled: bool | None = None
    tls_cert_path: str | None = None
    tls_key_path: str | None = None
    tls_host: str | None = None
    tls_port: int | None = None
    http_port: int | None = None
    tls_auto_generate: bool | None = None
    tls_cert_days: int | None = None
    tls_country: str | None = None
    tls_state: str | None = None
    tls_locality: str | None = None
    tls_organization: str | None = None
    tls_common_name: str | None = None


class TLSRegenerateCertResponse(BaseModel):
    message: str
    cert_path: str
    key_path: str


class ADConfigResponse(BaseModel):
    ad_enabled: bool
    ad_server: str | None
    ad_server_backup: str | None
    ad_base_dn: str | None
    ad_bind_dn: str | None
    ad_user_filter: str | None
    ad_group_filter: str | None
    ad_use_ssl: bool
    ad_require_membership: bool

    model_config = {"from_attributes": True}


class ADConfigUpdate(BaseModel):
    ad_enabled: bool | None = None
    ad_server: str | None = None
    ad_server_backup: str | None = None
    ad_base_dn: str | None = None
    ad_bind_dn: str | None = None
    ad_bind_password: str | None = None
    ad_user_filter: str | None = None
    ad_group_filter: str | None = None
    ad_use_ssl: bool | None = None
    ad_require_membership: bool | None = None


class ADGroupMappingResponse(BaseModel):
    id: int
    ad_group_dn: str
    ad_group_name: str
    netloom_group_id: int
    netloom_group_name: str | None = None
    enabled: bool
    priority: int
    org_id: int | None = None  # organization people of this mapping land in (None: Default)
    org_name: str | None = None

    model_config = {"from_attributes": True}


class ADGroupMappingCreate(BaseModel):
    ad_group_dn: str
    ad_group_name: str
    netloom_group_id: int
    enabled: bool = True
    priority: int = 0
    org_id: int | None = None


class ADGroupMappingUpdate(BaseModel):
    netloom_group_id: int | None = None
    enabled: bool | None = None
    priority: int | None = None
    org_id: int | None = None  # explicit null: back to Default


class ADGroupMappingBulkCreate(BaseModel):
    mappings: list[ADGroupMappingCreate]


class ADGroupsFromADResponse(BaseModel):
    groups: list[dict]


class LatencyResult(BaseModel):
    latency_ms: float
    jitter_ms: float
    samples: int


class DownloadResult(BaseModel):
    speed_mbps: float
    bytes_transferred: int
    duration_ms: float


class UploadResult(BaseModel):
    speed_mbps: float
    bytes_transferred: int
    duration_ms: float


class SpeedTestRequest(BaseModel):
    download_size_mb: float = 1.0
    upload_size_mb: float = 1.0
    latency_samples: int = 10


class SpeedTestResult(BaseModel):
    latency: LatencyResult
    download: DownloadResult
    upload: UploadResult
    quality_score: float
    quality_label: str
