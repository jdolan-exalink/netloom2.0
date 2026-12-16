import client from "./client";
import type { Peer, RoadWarriorCreate, BranchOfficeCreate, PermissionSummary, PeerSyncStatus, MetricsRange, PeerMetrics } from "@/types/peer";

function buildSameOriginApiUrl(path: string): string {
  if (typeof window === "undefined") {
    return path;
  }
  return new URL(path, window.location.origin).toString();
}

export const peersApi = {
  list: (peer_type?: string) =>
    client.get<Peer[]>("/peers", { params: peer_type ? { peer_type } : {} }),

  get: (id: number) => client.get<Peer>(`/peers/${id}`),

  createRoadWarrior: (data: RoadWarriorCreate) =>
    client.post<Peer>("/peers/roadwarrior", data),

  createBranchOffice: (data: BranchOfficeCreate) =>
    client.post<Peer>("/peers/branch-office", data),

  update: (id: number, data: Partial<Peer> & { username?: string; password?: string }) =>
    client.patch<Peer>(`/peers/${id}`, data),

  updateGroups: (id: number, peer_ids: number[]) =>
    client.post<Peer>(`/peers/${id}/groups`, { peer_ids }),

  revoke: (id: number) => client.delete<{ message: string }>(`/peers/${id}`),

  /** Superadmin (role admin): move the device to another organization. */
  moveOrg: (id: number, org_id: number) => client.post<Peer>(`/peers/${id}/move-org`, { org_id }),

  toggle: (id: number) => client.post<Peer>(`/peers/${id}/toggle`),

  /** Device approval: let a new device, or its new key, in. */
  approve: (id: number) => client.post<Peer>(`/peers/${id}/approve`),

  /** Device approval: discard the new key (returns the device), or delete the new device. */
  setPostureExempt: (id: number, exempt: boolean) => client.put<Peer>(`/peers/${id}/posture-exempt`, { exempt }),
  /** Session expiry: leave the device out (or put it back). */
  setSessionExpiryExempt: (id: number, exempt: boolean) =>
    client.put<Peer>(`/peers/${id}/session-expiry-exempt`, { exempt }),
  /** Session expiry: expire the device's session now; it needs a new sign-in. */
  requireLogin: (id: number) => client.post<Peer>(`/peers/${id}/require-login`),
  reject: (id: number) => client.post<Peer | { deleted: true }>(`/peers/${id}/reject`),

  regenerateKeys: (id: number) => client.post<Peer>(`/peers/${id}/regenerate-keys`),

  configUrl: (id: number) => buildSameOriginApiUrl(`/api/peers/${id}/config`),

  mikrotikConfigUrl: (id: number) => buildSameOriginApiUrl(`/api/peers/${id}/config/mikrotik`),

  opnsenseConfigUrl: (id: number) => buildSameOriginApiUrl(`/api/peers/${id}/config/opnsense`),

  qrcodeUrl: (id: number) => buildSameOriginApiUrl(`/api/peers/${id}/qrcode`),

  getPermissions: (id: number) =>
    client.get<PermissionSummary>(`/peers/${id}/permissions`),

  /** Traffic and connection history (raw samples up to 24 h, hourly rollups beyond). */
  getMetrics: (id: number, range: MetricsRange, tz: string) =>
    client.get<PeerMetrics>(`/peers/${id}/metrics`, { params: { range, tz } }),

  acknowledgeConfig: (id: number, revision: number) => client.post(`/peers/${id}/config/ack`, { revision }),

  updateMikrotik: (id: number, iface: string) => client.get<string>(`/peers/${id}/config/update-mikrotik`, { params: { interface: iface } }),

  getSyncStatus: (id: number) =>
    client.get<PeerSyncStatus>(`/peers/${id}/sync-status`),

  upsertOverride: (id: number, network_id: number, action: "allow" | "deny", reason?: string) =>
    client.post(`/peers/${id}/overrides`, { network_id, action, reason }),

  deleteOverride: (id: number, network_id: number) =>
    client.delete(`/peers/${id}/overrides/${network_id}`),
};
