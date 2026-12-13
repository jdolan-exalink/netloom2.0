export type ResourceProtocol = "tcp" | "udp" | "both";

export interface IpGroupEntry {
  id: number;
  ip_group_id: number;
  ip_address: string;
  protocol: ResourceProtocol | null;
  port_start: number | null;
  port_end: number | null;
  /** Human readable form, e.g. "tcp/5432" or "tcp/8000-8100"; null for a full IP. */
  port_label: string | null;
  label: string | null;
  created_at: string;
}

export interface IpGroupEntryInput {
  ip_address: string;
  protocol?: ResourceProtocol | null;
  port_start?: number | null;
  port_end?: number | null;
  label?: string | null;
}

export interface IpGroup {
  id: number;
  name: string;
  network_id: number;
  network_name: string | null;
  subnet: string | null;
  description: string | null;
  entry_count: number;
  entries: IpGroupEntry[];
  created_at: string;
  updated_at: string;
}
