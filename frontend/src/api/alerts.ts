import client from "./client";

export type AlertSeverity = "info" | "warning" | "critical";

export interface Alert {
  id: number;
  kind: string;
  severity: AlertSeverity;
  subject: string | null;
  subject_id: number | null;
  message: string;
  created_at: string;
  resolved_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: number | null;
}

export interface ChecklistItem {
  id: string;
  done: boolean;
  link: string;
  optional: boolean;
}

export interface Checklist {
  items: ChecklistItem[];
  done: number;
  total: number;
}

export const alertsApi = {
  list: (state: "open" | "all" = "open") => client.get<Alert[]>("/alerts", { params: { state } }),
  ack: (id: number) => client.post<Alert>(`/alerts/${id}/ack`),
  checklist: () => client.get<Checklist>("/setup/checklist"),
};

/** The API returns naive UTC datetimes ("2026-12-13T12:00:00"): read them as UTC. */
export function parseServerDate(value: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
}
