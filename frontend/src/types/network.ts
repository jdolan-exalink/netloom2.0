export interface Network {
  id: number;
  name: string;
  subnet: string;
  description: string | null;
  network_type: "lan" | "vpn";
  is_default: boolean;
  nat_enabled: boolean;
  /** Reachable by devices in posture quarantine. */
  remediation?: boolean;
  /** The ACTIVE gateway site: the backup while failed over. */
  peer_id: number | null;
  gateway_ip: string | null;
  /** Route failover: the site that takes the network when the primary has no tunnel. */
  backup_peer_id?: number | null;
  /** The primary while the backup is in use (null: on the primary). */
  failover_from_peer_id?: number | null;
  failover_at?: string | null;
  peer_count: number;
  peers: Array<{
    id: number;
    name: string;
    peer_type: string;
    assigned_ip: string;
    device_type: string | null;
  }>;
}

export interface PeerGroup {
  id: number;
  name: string;
  description: string | null;
  member_count: number;
  org_id?: number;
}

export interface Policy {
  id: number;
  org_id?: number;
  source_group_id: number;
  source_group_name: string | null;
  dest_group_id: number | null;
  dest_group_name: string | null;
  dest_ip_group_id: number | null;
  dest_ip_group_name: string | null;
  direction: "outbound" | "inbound" | "both";
  action: "allow" | "deny";
  enabled: boolean;
  /** Allow only: the posture checks a device must pass for the rule to apply. */
  posture_check_ids?: number[];
  position: number;
  created_at: string;
  updated_at: string;
}

export interface FirewallStatus {
  firewall_enabled: boolean;
}

export interface PolicyMatrixCell {
  action: "allow" | "deny" | null;
  policy_id: number | null;
  direction: "outbound" | "inbound" | "both" | null;
}

export interface PolicyMatrixRow {
  source_group_id: number;
  source_group_name: string;
  dest_groups: Record<number, PolicyMatrixCell>;
}

export interface PolicyMatrix {
  source_groups: PolicyMatrixRow[];
  dest_group_ids: number[];
  dest_group_names: Record<number, string>;
}
