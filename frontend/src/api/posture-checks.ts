import client from "./client";

/** A named posture check that allow rules may require (docs/CLIENT_API.md, "Device posture"). */
export interface PostureCheck {
  id: number;
  org_id: number;
  name: string;
  description: string | null;
  /** Platform → minimum version; a missing platform has no minimum. */
  min_os: Record<string, string>;
  disk_encryption: boolean;
  antivirus: boolean;
  firewall: boolean;
  managed: boolean;
  /** Country of the device's public IP: allow only, or block, these ISO 3166-1 alpha-2 codes. */
  location: LocationRule | null;
  /** CIDR ranges for the public source IP and for the local networks the app reports. */
  network: NetworkRule | null;
  /** Platform (windows, macos, linux) → names or paths that must be running. */
  processes: Record<string, string[]>;
  /** Allow rules (rules and access-matrix cells) that require it. */
  rule_count: number;
  /** People's devices that do not pass it (no report counts as failing). */
  failing_devices: number;
}

export type PostureCheckInput = Pick<
  PostureCheck,
  "name" | "min_os" | "disk_encryption" | "antivirus" | "firewall" | "managed" | "location" | "network" | "processes"
> & {
  description: string | null;
};

export type RuleAction = "allow" | "deny";

export interface LocationRule {
  action: RuleAction;
  countries: string[];
}

export interface RangeRule {
  action: RuleAction;
  cidrs: string[];
}

export interface NetworkRule {
  /** The public source IP the hub sees. */
  public: RangeRule | null;
  /** The local networks the app reports. */
  local: RangeRule | null;
}

/** The country database location checks use (GET /posture-checks/geoip). */
export interface GeoIpStatus {
  loaded: boolean;
  /** Where the server looks for it (system accounts only). */
  path: string | null;
  database_type: string | null;
  build_date: string | null;
  error: string | null;
}

/** 409 on delete: the rules that still require the check. */
export interface PostureCheckInUse {
  message: string;
  rules: { kind: "policy" | "access"; id: number; label: string }[];
}

export const postureChecksApi = {
  list: () => client.get<PostureCheck[]>("/posture-checks"),
  geoip: () => client.get<GeoIpStatus>("/posture-checks/geoip"),
  create: (data: PostureCheckInput) => client.post<PostureCheck>("/posture-checks", data),
  update: (id: number, data: Partial<PostureCheckInput>) => client.patch<PostureCheck>(`/posture-checks/${id}`, data),
  remove: (id: number, force = false) => client.delete(`/posture-checks/${id}`, { params: force ? { force: true } : undefined }),
};
