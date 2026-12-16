import client from "./client";

/** Event export to SIEMs (docs/SIEM.md): /api/system/event-export, superadmin only. */
export type DestinationKind = "webhook" | "syslog";

export interface WebhookConfig {
  /** Write-only: the API returns it masked (scheme://host[:port]/…); omit it on update to keep it. */
  url?: string;
  header_name?: string | null;
  format: "json" | "ndjson";
}

export interface SyslogConfig {
  host: string;
  port: number;
  transport: "udp" | "tcp" | "tls";
  format: "json" | "cef";
  facility?: number;
  ca_pem?: string | null;
}

export interface DestinationStatus {
  last_success_at: string | null;
  last_error: string | null;
  last_error_at: string | null;
  queued: number;
  failed: number;
  dropped: number;
}

export interface Destination {
  id: number;
  name: string;
  kind: DestinationKind;
  enabled: boolean;
  config: WebhookConfig & SyslogConfig;
  has_header_value: boolean;
  has_hmac_secret: boolean;
  /** null: every organization. */
  org_ids: number[] | null;
  /** null: every action. */
  action_prefixes: string[] | null;
  connection_events: boolean;
  created_at: string;
  status: DestinationStatus;
}

/** Secrets: omit to keep the saved one, "" to clear it. */
export interface DestinationInput {
  name?: string;
  kind?: DestinationKind;
  enabled?: boolean;
  config?: WebhookConfig | SyslogConfig;
  header_value?: string;
  hmac_secret?: string;
  org_ids?: number[] | null;
  action_prefixes?: string[] | null;
  connection_events?: boolean;
}

const BASE = "/system/event-export/destinations";

export const eventExportApi = {
  list: () => client.get<Destination[]>(BASE),
  create: (data: DestinationInput) => client.post<Destination>(BASE, data),
  update: (id: number, data: DestinationInput) => client.put<Destination>(`${BASE}/${id}`, data),
  remove: (id: number) => client.delete(`${BASE}/${id}`),
  test: (id: number) => client.post<{ ok: boolean; error: string | null }>(`${BASE}/${id}/test`),
  status: (id: number) => client.get<DestinationStatus>(`${BASE}/${id}/status`),
};
