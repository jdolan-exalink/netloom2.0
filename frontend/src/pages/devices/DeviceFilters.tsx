import { Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import { deviceState } from "@/lib/deviceState";
import { cn } from "@/lib/utils";
import type { Peer } from "@/types/peer";

export type DeviceFilter = "all" | "connected" | "disconnected" | "pending" | "approval" | "posture" | "session" | "sites";
export const DEVICE_FILTERS: DeviceFilter[] = ["all", "connected", "disconnected", "pending", "approval", "posture", "session", "sites"];

/** Device approval: a new device or a new key waits for an admin. */
export function awaitsApproval(peer: Peer): boolean {
  return !peer.revoked_at && (peer.approval_status === "pending" || !!peer.pending_public_key);
}

/** Device posture: fails the security requirements (or is in quarantine), unless exempt. */
export function failsPosture(peer: Peer): boolean {
  return !peer.revoked_at && !peer.posture_exempt && (peer.posture_status === "failing" || !!peer.posture_quarantined);
}

/** Session expiry: no access until its person signs in again. */
export function sessionExpired(peer: Peer): boolean {
  return !peer.revoked_at && !!peer.session_expired;
}

function matchesFilter(peer: Peer, filter: DeviceFilter, now: number): boolean {
  if (filter === "all") return true;
  if (filter === "sites") return peer.peer_type === "branch_office";
  if (filter === "approval") return awaitsApproval(peer);
  if (filter === "posture") return failsPosture(peer);
  if (filter === "session") return sessionExpired(peer);
  const s = deviceState(peer, now);
  if (filter === "connected") return s.tunnel === "yes";
  if (filter === "disconnected") return s.tunnel !== "yes";
  return s.config !== "applied";
}

function matchesQuery(peer: Peer, q: string): boolean {
  if (!q) return true;
  return [peer.name, peer.owner, peer.assigned_ip, peer.os, peer.description]
    .filter(Boolean)
    .some((v) => String(v).toLowerCase().includes(q));
}

/** Devices shown on the Equipos screen: everything except the server's own peer. */
export function listableDevices(peers: Peer[]): Peer[] {
  return peers.filter((p) => !p.is_system && p.peer_type !== "server");
}

export function filterDevices(peers: Peer[], query: string, filter: DeviceFilter, now: number): Peer[] {
  const q = query.trim().toLowerCase();
  return listableDevices(peers).filter((p) => matchesQuery(p, q) && matchesFilter(p, filter, now));
}

interface Props {
  peers: Peer[];
  query: string;
  onQuery: (q: string) => void;
  filter: DeviceFilter;
  onFilter: (f: DeviceFilter) => void;
  now: number;
}

export function DeviceFilters({ peers, query, onQuery, filter, onFilter, now }: Props) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center gap-2.5">
      <label className="relative flex min-w-0 flex-[1_1_260px] items-center sm:max-w-sm">
        <span className="sr-only">{t("devices.search")}</span>
        <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
        <input
          type="search"
          aria-label={t("devices.search")}
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder={t("devices.searchPlaceholder")}
          className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
        />
      </label>
      <div role="group" aria-label={t("devices.filters.label")} className="flex flex-wrap gap-2">
        {DEVICE_FILTERS.map((f) => {
          const active = f === filter;
          const count = filterDevices(peers, "", f, now).length;
          return (
            <button
              key={f}
              type="button"
              aria-pressed={active}
              onClick={() => onFilter(f)}
              className={cn(
                "flex min-h-11 items-center gap-2 rounded-full border px-4 text-sm font-semibold",
                active
                  ? "border-primary-container bg-primary-container text-on-primary-container"
                  : "border-outline-variant bg-surface-1 text-on-surface-variant hover:text-on-surface",
              )}
            >
              {t(`devices.filters.${f}`)}
              <span className="font-mono text-xs opacity-80">{count}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
