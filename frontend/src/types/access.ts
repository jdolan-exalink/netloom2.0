export type CellAction = "allow" | "deny" | "none";

export interface AccessMatrix {
  firewall_enabled: boolean;
  groups: { id: number; name: string; device_count: number }[];
  networks: { id: number; name: string; subnet: string; site_name: string | null }[];
  cells: { group_id: number; network_id: number; action: "allow" | "deny" }[];
}

export interface AccessChange {
  group_id: number;
  network_id: number;
  action: CellAction;
}

export interface AccessCheckResult {
  allowed: boolean;
  reason: "firewall_off" | "allowed" | "denied" | "no_rule" | "no_network" | "disabled";
  network_id: number | null;
  network_name: string | null;
  via: { kind: "group" | "user" | "override" | "direct" | "ip_rule" | "policy"; name: string | null }[];
  /** When access is limited to specific ports, e.g. ["192.168.70.4 tcp/5432"]. */
  ports?: string[];
}

export interface Enforcement {
  firewall_enabled: boolean;
  mesh_enabled: boolean;
  /** Mesh agents seen in the last minutes. */
  mesh_agents: number;
  /** Of those, how many enforce the rules locally (nftables). */
  filtering_agents: number;
}
