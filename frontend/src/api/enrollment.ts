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
  /** VPN network the machines join (null: the default network). */
  overlay_id?: number | null;
  overlay_name?: string | null;
  preapproved?: boolean;
}

export interface EnrollmentKeyCreate {
  name: string;
  reusable: boolean;
  max_uses: number | null;
  expires_in_hours: number | null;
  group_ids: number[];
  tunnel_mode: "split" | "full";
  overlay_id?: number | null;
  /** Machines joining with the key skip device approval (default true). */
  preapproved?: boolean;
}

/** Single-use key for the mobile app's QR scan (POST /api/enrollment-keys/qr). */
export interface EnrollmentQrCreate {
  name?: string;
  expires_in_hours: number;
  overlay_id?: number | null;
}

export interface EnrollmentQrCreated extends EnrollmentKey {
  key: string;
  /** netloom://enroll?v=1&server=…&fp=…&key=…&net=… (docs/CLIENT_API.md, "QR enrollment"). */
  uri: string;
  server: string;
  fingerprint: string;
  net: string;
}

export interface InstallInfo {
  client_api_url: string | null;
  cert_sha256: string | null;
  spki_pin: string | null;
  platforms?: string[];
}

// The axios client is rooted at /api.
const BASE = "/enrollment-keys";

export const enrollmentApi = {
  list: () => client.get<EnrollmentKey[]>(BASE),
  create: (data: EnrollmentKeyCreate) => client.post<EnrollmentKey & { key: string }>(BASE, data),
  revoke: (id: number) => client.delete(`${BASE}/${id}`),
  createQr: (data: EnrollmentQrCreate) => client.post<EnrollmentQrCreated>(`${BASE}/qr`, data),
  installInfo: () => client.get<InstallInfo>(`${BASE}/install-info`),
};

export type AgentPlatform = "linux" | "windows" | "macos";

// Everything pasted into a shell must match these: no quotes, spaces, `$` or newlines can get in.
const SAFE = {
  url: /^https:\/\/([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?$/,
  key: /^nlek_[A-Za-z0-9_-]{1,128}$/,
  cert: /^[0-9A-Fa-f]{64}$/,
  spki: /^sha256\/\/[A-Za-z0-9+/]+={0,2}$/,
};

export class UnsafeInstallValue extends Error {}

interface InstallParams {
  url: string;
  key: string;
  cert: string | null;
  spki: string | null;
}

/** Values for the install commands, validated: throws UnsafeInstallValue instead of building a command. */
export function installParams(info: InstallInfo, key: string, fallbackHost: string): InstallParams {
  const url = info.client_api_url ?? `https://${fallbackHost}:7772`;
  const p = { url, key, cert: info.cert_sha256 || null, spki: info.spki_pin || null };
  if (!SAFE.url.test(p.url)) throw new UnsafeInstallValue("url");
  if (!SAFE.key.test(p.key)) throw new UnsafeInstallValue("key");
  if (p.cert && !SAFE.cert.test(p.cert)) throw new UnsafeInstallValue("cert_sha256");
  if (p.spki && !SAFE.spki.test(p.spki)) throw new UnsafeInstallValue("spki_pin");
  return p;
}

/** Shell script an admin pastes as root on the Linux machine: installs the agent as a systemd service. */
export function installScript(info: InstallInfo, key: string, fallbackHost: string): string {
  const { url, cert, spki } = installParams(info, key, fallbackHost);
  const pin = spki ? `--pinnedpubkey '${spki}' -k` : "";
  return [
    "set -e",
    `curl -fsS ${pin} '${url}/api/v1/client/agent/linux' -o /usr/local/bin/netloom-agent`.replace(/  +/g, " "),
    "chmod 755 /usr/local/bin/netloom-agent",
    "install -d -m 700 /etc/netloom",
    "umask 077",
    "cat > /etc/netloom/agent.env <<'EOF'",
    `NETLOOM_URL=${url}`,
    ...(cert ? [`NETLOOM_CERT_SHA256=${cert}`] : []),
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

/** Windows PowerShell (5.1, as Administrator): checks the certificate fingerprint, then runs the installer. */
export function windowsCommand(info: InstallInfo, key: string, fallbackHost: string): string {
  const { url, cert } = installParams(info, key, fallbackHost);
  return [
    "[Net.ServicePointManager]::SecurityProtocol = 'Tls12'",
    ...(cert
      ? [
          "[Net.ServicePointManager]::ServerCertificateValidationCallback = { param($s, $c) " +
            "(-join ([Security.Cryptography.SHA256]::Create().ComputeHash($c.GetRawCertData()) | ForEach-Object { $_.ToString('x2') })) " +
            `-eq '${cert.toLowerCase()}' }`,
        ]
      : []),
    `& ([scriptblock]::Create((irm '${url}/api/v1/client/agent/install/windows'))) -Url '${url}' -EnrollKey '${key}'` +
      (cert ? ` -CertSha256 '${cert.toLowerCase()}'` : ""),
  ].join("\n");
}

/** macOS Terminal: downloads the installer (pinned) and runs it with sudo. */
export function macosCommand(info: InstallInfo, key: string, fallbackHost: string): string {
  const { url, cert, spki } = installParams(info, key, fallbackHost);
  const pin = spki ? ` --pinnedpubkey '${spki}' -k` : "";
  const args = [`--url '${url}'`, `--enroll-key '${key}'`];
  if (cert) args.push(`--cert-sha256 '${cert}'`);
  if (spki) args.push(`--spki-pin '${spki}'`);
  return `curl -fsS${pin} '${url}/api/v1/client/agent/install/macos' | sudo bash -s -- ${args.join(" ")}`;
}

export function installCommand(platform: AgentPlatform, info: InstallInfo, key: string, fallbackHost: string): string {
  if (platform === "windows") return windowsCommand(info, key, fallbackHost);
  if (platform === "macos") return macosCommand(info, key, fallbackHost);
  return installScript(info, key, fallbackHost);
}
