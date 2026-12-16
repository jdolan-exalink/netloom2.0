export type PeerType = "roadwarrior" | "branch_office" | "server";
export type DeviceType = "laptop" | "ios" | "android" | "router" | "server" | "user";
export type TunnelMode = "full" | "split";
export type SyncStatus = "green" | "yellow" | "red";

export interface Peer {
  id: number;
  name: string;
  /** Multitenant servers: the device's organization. */
  org_id?: number;
  description: string | null;
  peer_type: PeerType;
  device_type: DeviceType | null;
  os: string | null;
  /** NetLoom client version from its User-Agent (null for routers and agents). */
  client_version?: string | null;
  /** The hub tunnel mixes a preshared key delivered over post-quantum TLS (docs/POST-QUANTUM.md). */
  pq_protected?: boolean;
  public_key: string;
  /** "client": the device generated its key pair; the server has no private key. */
  key_source?: "server" | "client";
  key_rotated_at?: string | null;
  assigned_ip: string;
  network_id: number | null;
  /** Extra VPN network (overlay); null: the default one (wg0). */
  overlay_id?: number | null;
  overlay_name?: string | null;
  tunnel_mode: TunnelMode;
  remote_subnets: string[];
  dns: string | null;
  persistent_keepalive: number;
  is_enabled: boolean;
  /** Device approval: "pending" = a new device waiting for an admin (and disabled meanwhile). */
  approval_status?: "approved" | "pending";
  /** A new key from another computer, waiting for approval; the current key keeps working. */
  pending_public_key?: string | null;
  /** Device posture: ok | failing | unknown (null: never evaluated). */
  posture_status?: string | null;
  posture_failures?: { check: string; message: string }[];
  posture_report?: Record<string, unknown> | null;
  posture_reported_at?: string | null;
  posture_exempt?: boolean;
  /** What each MDM/EDR integration says about the device (docs/MDM-EDR.md). */
  posture_mdm?: { integration: string; integration_id?: number | null; provider: string | null; compliant: boolean; detail: string | null;
    matched_by: "serial" | "hostname"; seen_at: string }[];
  posture_quarantined?: boolean;
  /** Session expiry: on for this device (setting on, a person's device, not exempt). */
  session_expiry_applies?: boolean;
  session_started_at?: string | null;
  session_expires_at?: string | null;
  /** No access until its person signs in again. */
  session_expired?: boolean;
  session_expiry_exempt?: boolean;
  /** Per-rule posture checks of the device's organization and what each made of it. */
  posture_checks?: { id: number; name: string; status: "ok" | "failing" | "unknown"; failures: { check: string; message: string }[] }[];
  /** The public source IP the hub sees (WireGuard endpoint or the app's heartbeat) and its GeoIP country. */
  posture_public_ip?: string | null;
  posture_public_ip_source?: "wireguard" | "api" | null;
  posture_public_ip_at?: string | null;
  posture_country?: string | null;
  /** Last seen longer ago than the server's window: location and network checks fail. */
  posture_public_ip_stale?: boolean;
  is_system: boolean;
  group_ids: number[];
  created_at: string;
  updated_at: string;
  revoked_at: string | null;
  is_online: boolean;
  sync_status: SyncStatus;
  sync_message: string;
  config_revision: number;
  applied_config_revision: number | null;
  last_config_applied_at: string | null;
  last_config_downloaded_at: string | null;
  last_seen_at: string | null;
  last_handshake: number;
  owner: string | null;
  /** Traffic over the last 24 hours (device list only). */
  rx_24h?: number | null;
  tx_24h?: number | null;
}

export interface PeerStatus {
  id: number;
  name: string;
  peer_type: PeerType;
  device_type: string | null;
  assigned_ip: string;
  is_enabled: boolean;
  is_online: boolean;
  endpoint: string | null;
  last_handshake: number;
  rx_bytes: number;
  tx_bytes: number;
  os: string | null;
}

export interface RoadWarriorCreate {
  name: string;
  device_type: DeviceType;
  tunnel_mode: TunnelMode;
  network_id?: number | null;
  overlay_id?: number | null;
  dns?: string;
  group_ids: number[];
  persistent_keepalive: number;
  /** Local login account created (or linked) in the NetLoom database. */
  username?: string;
  password?: string;
}

export interface BranchOfficeCreate {
  name: string;
  device_type: "router" | "server";
  network_id?: number | null;
  remote_subnets: string[];
  overlay_id?: number | null;
  dns?: string;
  group_ids: number[];
  persistent_keepalive: number;
}

export interface PermissionSummary {
  group_policies: Array<{ source_group_id: number; dest_group_id: number; action: string; direction: string }>;
  overrides: Array<{ network_id: number; network_name: string; subnet: string; action: "allow" | "deny" }>;
  final_cidrs: string[];
}

export interface PeerSyncStatus {
  peer_id: number;
  peer_name: string;
  sync_status: SyncStatus;
  sync_message: string;
  is_online: boolean;
  last_config_downloaded_at: string | null;
  last_config_changed_at: string | null;
}

export type MetricsRange = "1h" | "24h" | "7d" | "30d";

export interface MetricBucket {
  ts: string;
  /** Bytes the hub received from the device (its upload). */
  rx: number;
  /** Bytes the hub sent to the device (its download). */
  tx: number;
  /** Share of the bucket with a recent handshake; null = no data. */
  connected_ratio: number | null;
}

export interface PeerMetrics {
  range: MetricsRange;
  /** Time zone the 6 h and day buckets are aligned to. */
  tz: string;
  bucket_seconds: number;
  sample_interval: number;
  buckets: MetricBucket[];
  totals: { rx: number; tx: number; connected_ratio: number | null };
  last_handshake: number;
  last_connected_at: string | null;
}
