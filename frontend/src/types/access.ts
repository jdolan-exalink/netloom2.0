export type CellAction = "allow" | "deny" | "none";

export interface AccessMatrix {
  firewall_enabled: boolean;
  groups: { id: number; name: string; device_count: number; org_id?: number }[];
  networks: { id: number; name: string; subnet: string; site_name: string | null }[];
  cells: { group_id: number; network_id: number; action: "allow" | "deny"; posture_check_ids?: number[] }[];
}

export interface AccessChange {
  group_id: number;
  network_id: number;
  action: CellAction;
  /** Omitted: the cell keeps its posture checks (a deny drops them). */
  posture_check_ids?: number[];
}

export interface AccessCheckResult {
  allowed: boolean;
  reason:
    | "firewall_off"
    | "allowed"
    | "denied"
    | "no_rule"
    | "no_network"
    | "disabled"
    | "posture"
    | "domain_unknown"
    | "domain_unresolved"
    | "domain_wildcard"
    | "domain_ipv6_only"
    | "domain_no_route";
  network_id: number | null;
  network_name: string | null;
  via: { kind: "group" | "user" | "override" | "direct" | "ip_rule" | "policy" | "posture_check"; name: string | null }[];
  /** When access is limited to specific ports, e.g. ["192.168.70.4 tcp/5432"]. */
  ports?: string[];
  /** A domain destination: the addresses the hub stored for it (never resolved for the test). */
  domain?: string | null;
  resolved_ips?: string[];
  resolved_at?: string | null;
  /** When one of the domain's addresses is blocked: which (the rest of the result explains it). */
  blocked_ip?: string | null;
}

export interface Enforcement {
  firewall_enabled: boolean;
  mesh_enabled: boolean;
  /** Mesh agents seen in the last minutes. */
  mesh_agents: number;
  /** Of those, how many enforce the rules locally (nftables). */
  filtering_agents: number;
}
