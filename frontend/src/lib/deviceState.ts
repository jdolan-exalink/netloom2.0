import type { TFunction } from "i18next";
import type { Peer } from "@/types/peer";

/** yes / no / never contacted / not applicable (sites have no client app). */
export type Presence = "yes" | "no" | "never" | "na";
export type ConfigState = "applied" | "pending" | "error";

export interface DeviceState {
  connected: Presence;
  tunnel: Presence;
  config: ConfigState;
  lastSeenAgoS: number | null;
  handshakeAgoS: number | null;
}

/** Same window the backend uses for WireGuard (ONLINE_THRESHOLD_SECONDS). */
export const CONNECTED_WINDOW_S = 180;

// A device that never downloaded its config is pending, not an error.
const CONFIG: Record<Peer["sync_status"], ConfigState> = { green: "applied", yellow: "pending", red: "pending" };

export function deviceState(peer: Peer, nowMs: number): DeviceState {
  const seenMs = peer.last_seen_at ? Date.parse(peer.last_seen_at) : NaN;
  const lastSeenAgoS = Number.isNaN(seenMs) ? null : Math.max(0, Math.round((nowMs - seenMs) / 1000));
  const handshakeAgoS = peer.last_handshake > 0 ? Math.max(0, Math.round(nowMs / 1000 - peer.last_handshake)) : null;

  let connected: Presence;
  if (peer.peer_type === "branch_office") connected = "na";
  else if (lastSeenAgoS === null) connected = "never";
  else connected = lastSeenAgoS <= CONNECTED_WINDOW_S ? "yes" : "no";

  const tunnel: Presence = peer.is_online ? "yes" : handshakeAgoS === null ? "never" : "no";

  return { connected, tunnel, config: CONFIG[peer.sync_status] ?? "pending", lastSeenAgoS, handshakeAgoS };
}

export function formatAgo(seconds: number | null, t: TFunction): string {
  if (seconds === null) return t("time.never");
  if (seconds < 60) return t("time.agoSeconds", { n: seconds });
  if (seconds < 3600) return t("time.agoMinutes", { n: Math.floor(seconds / 60) });
  if (seconds < 86400) return t("time.agoHours", { n: Math.floor(seconds / 3600) });
  return t("time.agoDays", { n: Math.floor(seconds / 86400) });
}
