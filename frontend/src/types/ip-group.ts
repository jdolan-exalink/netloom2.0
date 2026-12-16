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

/** A destination given by name (docs/DESTINOS-DOMINIO.md). */
export interface IpGroupDomain {
  id: number;
  ip_group_id: number;
  /** ASCII (IDNA) form; "*.empresa.local" for a wildcard. */
  name: string;
  /** Wildcards are DNS only: never resolved, they open nothing by themselves. */
  wildcard: boolean;
  protocol: ResourceProtocol | null;
  port_start: number | null;
  port_end: number | null;
  port_label: string | null;
  label: string | null;
  /** Last good answer, IPv4 first. IPv6 is shown but not applied (the hub firewall is IPv4 only). */
  resolved_ips: string[];
  resolved_at: string | null;
  last_attempt_at: string | null;
  next_resolve_at: string | null;
  last_error: string | null;
  /** Private answers (RFC1918, 100.64/10, ULA) from the public DNS are accepted. */
  trust_public_private?: boolean;
  /** Addresses of the last answer that were not applied, and why ("stale": dropped after 24 h). */
  dropped?: { ip: string; reason: string }[];
  created_at: string;
}

export interface IpGroupDomainInput {
  name: string;
  protocol?: ResourceProtocol | null;
  port_start?: number | null;
  port_end?: number | null;
  label?: string | null;
  trust_public_private?: boolean;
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
  /** Missing on hubs without domain destinations. */
  domain_count?: number;
  domains?: IpGroupDomain[];
  created_at: string;
  updated_at: string;
}
