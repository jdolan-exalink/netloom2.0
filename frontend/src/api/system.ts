import client from "./client";

export interface ServerConfig {
  id: number;
  interface_name: string;
  public_key: string;
  listen_port: number;
  address: string;
  dns: string | null;
  mtu: number | null;
  post_up: string | null;
  post_down: string | null;
  endpoint: string;
  client_retry_enabled: boolean;
  admin_port: number;
  api_http_port: number;
  api_https_port: number;
  api_http_enabled: boolean;
  mesh_enabled: boolean;
  device_approval_required: boolean;
  vpn_domain: string | null;
}

export interface ServerConfigUpdate {
  address?: string;
  listen_port?: number;
  endpoint?: string;
  dns?: string | null;
  mtu?: number | null;
  post_up?: string | null;
  post_down?: string | null;
  client_retry_enabled?: boolean;
  admin_port?: number;
  api_http_port?: number;
  api_https_port?: number;
  api_http_enabled?: boolean;
  mesh_enabled?: boolean;
  device_approval_required?: boolean;
  vpn_domain?: string | null;
}

export interface RegenerateKeyResponse {
  public_key: string;
  message: string;
}

export interface HealthResponse {
  status: string;
  db: string;
  wg_interface: string;
  tunnel_count: number;
  uptime_seconds: number;
  is_initialized: boolean;
  /** HA: this node holds the leader lock (always true on SQLite). Missing on older servers. */
  leader?: boolean;
}

export interface AutoBackupInfo {
  enabled: boolean;
  status: "ok" | "failed" | "pending" | "disabled" | "unsupported";
  schedule_hour: number;
  keep: number;
  last_success_at?: number | null;
  last_failure_at?: number | null;
  last_error?: string | null;
  last_file?: string | null;
  next_run_at?: number | null;
  message: string | null;
}

export interface BackupFile {
  name: string;
  size: number;
  modified_at: number;
  kind: "auto" | "manual" | "pre-deploy" | "before-restore";
}

export interface BackupInfo {
  supported: boolean;
  engine: "sqlite" | "postgresql";
  message: string | null;
  /** Missing on servers older than the automatic backups. */
  auto?: AutoBackupInfo;
  backups?: BackupFile[];
}

export interface SystemMetrics {
  ram_percent: number;
  ram_used_gb: number;
  ram_total_gb: number;
  cpu_percent: number;
  cpu_count: number;
  disk_percent: number;
  disk_used_gb: number;
  disk_total_gb: number;
}

export interface ADConfig {
  ad_enabled: boolean;
  ad_server: string | null;
  ad_server_backup: string | null;
  ad_base_dn: string | null;
  ad_bind_dn: string | null;
  ad_user_filter: string | null;
  ad_group_filter: string | null;
  ad_use_ssl: boolean;
  ad_require_membership: boolean;
}

export interface ADConfigUpdate {
  ad_enabled?: boolean;
  ad_server?: string | null;
  ad_server_backup?: string | null;
  ad_base_dn?: string | null;
  ad_bind_dn?: string | null;
  ad_bind_password?: string | null;
  ad_user_filter?: string | null;
  ad_group_filter?: string | null;
  ad_use_ssl?: boolean;
  ad_require_membership?: boolean;
}

export interface PostureSettings {
  mode: "warn" | "enforce";
  disk_encryption: boolean;
  antivirus: boolean;
  firewall: boolean;
  /** At least one MDM/EDR integration says the device is compliant (docs/MDM-EDR.md). */
  managed: boolean;
  /** Platform → minimum version ("10.0.19045"); a missing platform has no minimum. */
  min_os: Record<string, string>;
  counts: { ok: number; failing: number; unknown: number };
  /** People's devices that would be in quarantine with "enforce" now. */
  would_quarantine: number;
}

export type PostureUpdate = Partial<Pick<PostureSettings, "mode" | "disk_encryption" | "antivirus" | "firewall" | "managed" | "min_os">>;

/** Acceso → Postura → Vencimiento de sesión (docs/CLIENT_API.md, "Session expiry"). */
export interface SessionExpirySettings {
  /** Days after the last sign-in; null: off. */
  days: number | null;
  /** People's devices it applies to (not exempt). */
  devices: number;
  /** Of those, expired now. */
  expired: number;
  /** Expired right away with the previewed period. */
  would_expire: number;
}

export type DeviceIntegrationProvider = "intune" | "crowdstrike" | "sentinelone" | "webhook";

/** An MDM/EDR integration (docs/MDM-EDR.md). Secrets are never returned. */
export interface DeviceIntegration {
  id: number;
  provider: DeviceIntegrationProvider;
  name: string;
  enabled: boolean;
  config: Record<string, string>;
  has_secret: boolean;
  last_sync_at: string | null;
  last_error: string | null;
  device_count: number;
  /** Webhook: its token, only in the create/rotate answer. */
  token?: string | null;
}

export interface DeviceIntegrationCreate {
  provider: DeviceIntegrationProvider;
  name: string;
  config: Record<string, string>;
  secret?: string;
}

export interface SsoSettings {
  oidc_enabled: boolean;
  oidc_issuer: string | null;
  oidc_client_id: string | null;
  has_client_secret: boolean;
  oidc_button_label: string | null;
  mfa_required: boolean;
  /** Read-only: what to register at the identity provider. */
  redirect_uri: string;
  /** Unknown people of an organization's email domain become VPN users at their first SSO sign-in from the app. */
  oidc_client_autoprovision: boolean;
}

/** Partial update. `oidc_client_secret`: omit to keep the saved one, "" to clear it. */
export interface SsoUpdate {
  oidc_enabled?: boolean;
  oidc_issuer?: string | null;
  oidc_client_id?: string | null;
  oidc_client_secret?: string;
  oidc_button_label?: string | null;
  mfa_required?: boolean;
  oidc_client_autoprovision?: boolean;
}

export interface ADGroupMapping {
  id: number;
  ad_group_dn: string;
  ad_group_name: string;
  netloom_group_id: number;
  netloom_group_name: string | null;
  enabled: boolean;
  priority: number;
  /** Organization the people of this mapping land in (null: Default). */
  org_id?: number | null;
  org_name?: string | null;
}

export interface ADGroupMappingCreate {
  ad_group_dn: string;
  ad_group_name: string;
  netloom_group_id: number;
  enabled?: boolean;
  priority?: number;
  org_id?: number | null;
}

export interface ADGroupFromAD {
  dn: string;
  name: string;
  sam_name: string;
}

export interface DirectorySyncResult {
  at: string; created: number; updated: number; disabled: number; enabled: number; error: string | null;
}
export interface DirectorySyncSettings {
  enabled: boolean;
  interval_minutes: number;
  last_at: string | null;
  last_result: DirectorySyncResult | null;
}

export const systemApi = {
  getDirectorySync: () => client.get<DirectorySyncSettings>("/system/directory-sync"),
  updateDirectorySync: (data: Partial<Pick<DirectorySyncSettings, "enabled" | "interval_minutes">>) =>
    client.put<DirectorySyncSettings>("/system/directory-sync", data),
  runDirectorySync: () => client.post<DirectorySyncResult>("/system/directory-sync/run"),
  health: () => client.get<HealthResponse>("/system/health"),
  getServerConfig: () => client.get<ServerConfig>("/system/server-config"),
  updateServerConfig: (data: ServerConfigUpdate) =>
    client.put<ServerConfig>("/system/server-config", data),
  regenerateKey: () => client.post<RegenerateKeyResponse>("/system/server-config/regenerate-key"),
  applyConfig: () => client.post<{ message: string }>("/system/apply-config"),
  wgUp: () => client.post<{ message: string }>("/system/wg/up"),
  wgDown: () => client.post<{ message: string }>("/system/wg/down"),
  wgRestart: () => client.post<{ message: string }>("/system/wg/restart"),
  backup: () => client.post<{ message: string; path: string }>("/system/backup"),
  backupInfo: () => client.get<BackupInfo>("/system/backup/info"),
  getMetrics: () => client.get<SystemMetrics>("/system/metrics"),
  exportBackup: async () => {
    const response = await client.get("/system/backup/export", { responseType: "blob" });
    const contentDisposition = response.headers["content-disposition"] ?? "";
    const match = contentDisposition.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : "netloom_backup.zip";
    const url = URL.createObjectURL(response.data as Blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
  importBackup: (file: File) => {
    const formData = new FormData();
    formData.append("file", file);
    return client.post("/system/backup/import", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  getADConfig: () => client.get<ADConfig>("/system/ad"),
  updateADConfig: (data: ADConfigUpdate) => client.put<ADConfig>("/system/ad", data),
  testADConnection: () => client.post<{ success: boolean; error?: string; message?: string }>("/system/ad/test-connection"),
  getADGroupsFromServer: () => client.get<{ groups: ADGroupFromAD[] }>("/system/ad/groups"),
  getADGroupMappings: () => client.get<ADGroupMapping[]>("/system/ad/group-mappings"),
  createADGroupMapping: (data: ADGroupMappingCreate) => client.post<ADGroupMapping>("/system/ad/group-mappings", data),
  bulkCreateADGroupMappings: (mappings: ADGroupMappingCreate[]) => 
    client.post<ADGroupMapping[]>("/system/ad/group-mappings/bulk", { mappings }),
  updateADGroupMapping: (id: number, data: Partial<ADGroupMapping>) => 
    client.patch<ADGroupMapping>(`/system/ad/group-mappings/${id}`, data),
  deleteADGroupMapping: (id: number) => client.delete(`/system/ad/group-mappings/${id}`),
  getPosture: () => client.get<PostureSettings>("/system/posture"),
  updatePosture: (data: PostureUpdate) => client.put<PostureSettings>("/system/posture", data),
  getSessionExpiry: (days?: number) =>
    client.get<SessionExpirySettings>("/system/session-expiry", { params: days ? { days } : undefined }),
  updateSessionExpiry: (days: number | null) => client.put<SessionExpirySettings>("/system/session-expiry", { days }),
  listDeviceIntegrations: () => client.get<DeviceIntegration[]>("/system/device-integrations"),
  createDeviceIntegration: (data: DeviceIntegrationCreate) => client.post<DeviceIntegration>("/system/device-integrations", data),
  updateDeviceIntegration: (id: number, data: Partial<DeviceIntegrationCreate> & { enabled?: boolean }) =>
    client.put<DeviceIntegration>(`/system/device-integrations/${id}`, data),
  deleteDeviceIntegration: (id: number) => client.delete(`/system/device-integrations/${id}`),
  syncDeviceIntegration: (id: number) => client.post<DeviceIntegration>(`/system/device-integrations/${id}/sync`),
  rotateDeviceIntegrationToken: (id: number) => client.post<{ token: string }>(`/system/device-integrations/${id}/token`),
  getSso: () => client.get<SsoSettings>("/system/sso"),
  updateSso: (data: SsoUpdate) => client.put<SsoSettings>("/system/sso", data),
  testSso: () =>
    client.post<{ ok: boolean; authorization_endpoint?: string; token_endpoint?: string }>("/system/sso/test"),
  resetOnboarding: () => client.post<{ message: string }>("/onboarding/reset"),
};

export interface SpeedTestRequest {
  download_size_mb?: number;
  upload_size_mb?: number;
  latency_samples?: number;
}

export interface LatencyResult {
  latency_ms: number;
  jitter_ms: number;
  samples: number;
}

export interface DownloadResult {
  speed_mbps: number;
  bytes_transferred: number;
  duration_ms: number;
}

export interface UploadResult {
  speed_mbps: number;
  bytes_transferred: number;
  duration_ms: number;
}

export interface SpeedTestResult {
  latency: LatencyResult;
  download: DownloadResult;
  upload: UploadResult;
  quality_score: number;
  quality_label: string;
}

export interface LatencyTestResult {
  latency_ms: number;
  jitter_ms: number;
  samples: number;
  quality_score: number;
  quality_label: string;
}

export const speedTestApi = {
  runFullTest: (data?: SpeedTestRequest) =>
    client.post<SpeedTestResult>("/system/speedtest", data),
  runLatencyTest: (samples = 10) =>
    client.get<LatencyTestResult>(`/system/speedtest/latency?samples=${samples}`),
};
