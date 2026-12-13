import client from "./client";

export type RouterVendor = "mikrotik" | "opnsense";
export type SyncState = "in_sync" | "outdated" | "never" | "error" | "disabled";
export type SyncChannel = "router_ssh" | "app" | "manual";

export interface RouterTarget {
  id: number;
  peer_id: number;
  peer_name: string | null;
  vendor: RouterVendor;
  host: string;
  port: number;
  username: string;
  auth_method: "password" | "key";
  has_secret: boolean;
  interface_name: string;
  host_key_fingerprint: string | null;
  auto_sync: boolean;
  applied_revision: number | null;
  config_revision: number | null;
  outdated: boolean;
  last_status: string;
  last_message: string | null;
  last_checked_at: string | null;
  last_synced_at: string | null;
}

export interface SyncItem {
  peer_id: number;
  name: string;
  peer_type: "roadwarrior" | "branch_office" | "managed" | string;
  device_type: string | null;
  user: string | null;
  channel: SyncChannel;
  state: SyncState;
  message: string;
  config_revision: number;
  applied_revision: number | null;
  last_applied_at: string | null;
  last_seen_at: string | null;
  online: boolean;
  router: RouterTarget | null;
  /** Routes the device should have but does not, and the ones it should not carry. */
  missing_routes: string[];
  extra_routes: string[];
}

export interface SyncOverview {
  items: SyncItem[];
  counts: Partial<Record<SyncState, number>>;
}

export interface RouterInput {
  vendor: RouterVendor;
  host: string;
  port: number;
  username: string;
  auth_method: "password" | "key";
  interface_name: string;
  auto_sync: boolean;
  secret?: string | null;
}

export interface RouterResult {
  ok: boolean;
  status: string;
  message: string;
  identity?: string;
  host_key_fingerprint?: string | null;
  revision?: number;
  deployed?: boolean;
  in_sync?: boolean;
  differences?: string[];
  missing_routes?: string[];
  extra_routes?: string[];
  notes?: string[];
  warnings?: string[];
  commands?: string[];
}

export const syncApi = {
  overview: () => client.get<SyncOverview>("/sync/overview"),
  syncOutdatedRouters: () =>
    client.post<{ results: (RouterResult & { router_id: number; peer_id: number })[]; synced: number; total: number }>("/sync/routers"),
  createRouter: (data: RouterInput & { peer_id: number; secret: string }) => client.post<RouterTarget>("/routers", data),
  updateRouter: (id: number, data: RouterInput) => client.put<RouterTarget>(`/routers/${id}`, data),
  deleteRouter: (id: number) => client.delete(`/routers/${id}`),
  forgetHostKey: (id: number) => client.post<RouterTarget>(`/routers/${id}/forget-host-key`),
  test: (id: number) => client.post<RouterResult>(`/routers/${id}/test`),
  check: (id: number) => client.post<RouterResult>(`/routers/${id}/check`),
  preview: (id: number, mode: "sync" | "deploy") => client.get<RouterResult>(`/routers/${id}/preview`, { params: { mode } }),
  deploy: (id: number) => client.post<RouterResult>(`/routers/${id}/deploy`),
  sync: (id: number) => client.post<RouterResult>(`/routers/${id}/sync`),
};
