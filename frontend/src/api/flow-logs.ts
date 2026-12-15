import client from "./client";

/** One connection a VPN device opened, as the hub saw it (docs/FLOW-LOGS.md). Dates are naive UTC. */
export interface FlowLog {
  id: number;
  org_id: number;
  peer_id: number | null;
  peer_name: string | null;
  user_id: number | null;
  protocol: string;
  src_ip: string;
  src_port: number | null;
  dst_ip: string;
  dst_port: number | null;
  started_at: string | null;
  ended_at: string | null;
  bytes_out: number | null;
  bytes_in: number | null;
  packets_out: number | null;
  packets_in: number | null;
}

export interface FlowFilters {
  peer_id?: number;
  dst?: string;
  dst_port?: number;
  protocol?: string;
  since?: string;
  until?: string;
}

export interface FlowLogSettings {
  enabled: boolean;
  retention_days: number;
}

export interface FlowLogSettingsStatus extends FlowLogSettings {
  running: boolean;
  last_error: string | null;
}

export const flowLogsApi = {
  list: (params: FlowFilters & { limit?: number; offset?: number }) =>
    client.get<FlowLog[]>("/flow-logs", { params }),
  /** Fetched through the API client so the active organization header goes with it. */
  exportCsv: (params: FlowFilters) =>
    client.get<Blob>("/flow-logs/export.csv", { params, responseType: "blob" }),
  getSettings: () => client.get<FlowLogSettingsStatus>("/system/flow-logs"),
  updateSettings: (body: FlowLogSettings) => client.put<FlowLogSettingsStatus>("/system/flow-logs", body),
};
