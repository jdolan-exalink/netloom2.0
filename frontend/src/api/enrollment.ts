import client from "./client";

export type EnrollmentStatus = "active" | "expired" | "exhausted" | "revoked";

export interface EnrollmentKey {
  id: number;
  name: string;
  key_prefix: string;
  reusable: boolean;
  max_uses: number | null;
  uses: number;
  group_ids: number[];
  tunnel_mode: "split" | "full";
  device_type: string;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_at: string;
  status: EnrollmentStatus;
}

export interface EnrollmentKeyCreate {
  name: string;
  reusable: boolean;
  max_uses: number | null;
  expires_in_hours: number | null;
  group_ids: number[];
  tunnel_mode: "split" | "full";
}

export interface InstallInfo {
  client_api_url: string | null;
  cert_sha256: string | null;
  spki_pin: string | null;
}

// The axios client is rooted at /api.
const BASE = "/enrollment-keys";

export const enrollmentApi = {
  list: () => client.get<EnrollmentKey[]>(BASE),
  create: (data: EnrollmentKeyCreate) => client.post<EnrollmentKey & { key: string }>(BASE, data),
  revoke: (id: number) => client.delete(`${BASE}/${id}`),
  installInfo: () => client.get<InstallInfo>(`${BASE}/install-info`),
};

/** Shell script an admin pastes as root on the Linux machine: installs the agent as a systemd service. */
export function installScript(info: InstallInfo, key: string, fallbackHost: string): string {
  const url = info.client_api_url ?? `https://${fallbackHost}:7772`;
  const pin = info.spki_pin ? `--pinnedpubkey '${info.spki_pin}' -k` : "";
  return [
    "set -e",
    `curl -fsS ${pin} '${url}/api/v1/client/agent/linux' -o /usr/local/bin/netloom-agent`.replace(/  +/g, " "),
    "chmod 755 /usr/local/bin/netloom-agent",
    "install -d -m 700 /etc/netloom",
    "umask 077",
    "cat > /etc/netloom/agent.env <<'EOF'",
    `NETLOOM_URL=${url}`,
    ...(info.cert_sha256 ? [`NETLOOM_CERT_SHA256=${info.cert_sha256}`] : []),
    `NETLOOM_ENROLL_KEY=${key}`,
    "EOF",
    "cat > /etc/systemd/system/netloom-agent.service <<'EOF'",
    "[Unit]",
    "Description=NetLoom agent",
    "After=network-online.target",
    "Wants=network-online.target",
    "[Service]",
    "EnvironmentFile=/etc/netloom/agent.env",
    "ExecStart=/usr/bin/python3 /usr/local/bin/netloom-agent",
    "Restart=always",
    "RestartSec=5",
    "[Install]",
    "WantedBy=multi-user.target",
    "EOF",
    "systemctl daemon-reload",
    "systemctl enable --now netloom-agent",
  ].join("\n");
}
