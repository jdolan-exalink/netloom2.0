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
  /** Allow rules (rules and access-matrix cells) that require it. */
  rule_count: number;
  /** People's devices that do not pass it (no report counts as failing). */
  failing_devices: number;
}

export type PostureCheckInput = Pick<PostureCheck, "name" | "min_os" | "disk_encryption" | "antivirus" | "firewall" | "managed"> & {
  description: string | null;
};

/** 409 on delete: the rules that still require the check. */
export interface PostureCheckInUse {
  message: string;
  rules: { kind: "policy" | "access"; id: number; label: string }[];
}

export const postureChecksApi = {
  list: () => client.get<PostureCheck[]>("/posture-checks"),
  create: (data: PostureCheckInput) => client.post<PostureCheck>("/posture-checks", data),
  update: (id: number, data: Partial<PostureCheckInput>) => client.patch<PostureCheck>(`/posture-checks/${id}`, data),
  remove: (id: number, force = false) => client.delete(`/posture-checks/${id}`, { params: force ? { force: true } : undefined }),
};
