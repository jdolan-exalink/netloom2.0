import { useTranslation } from "react-i18next";
import { Building2, Laptop, RefreshCw, Wifi, type LucideIcon } from "lucide-react";
import { deviceState } from "@/lib/deviceState";
import { cn } from "@/lib/utils";
import type { Peer } from "@/types/peer";
import { listableDevices, type DeviceFilter } from "./DeviceFilters";

interface Props {
  peers: Peer[];
  filter: DeviceFilter;
  onFilter: (f: DeviceFilter) => void;
  now: number;
}

interface Tile {
  key: DeviceFilter;
  label: string;
  value: number;
  icon: LucideIcon;
  tone: string;
}

/** Headline numbers that double as one-click filters. */
export function DeviceStats({ peers, filter, onFilter, now }: Props) {
  const { t } = useTranslation();
  const all = listableDevices(peers);
  const states = all.map((p) => deviceState(p, now));

  const tiles: Tile[] = [
    { key: "all", label: t("devices.stats.total"), value: all.length, icon: Laptop, tone: "text-on-surface" },
    {
      key: "connected",
      label: t("devices.stats.connected"),
      value: states.filter((s) => s.tunnel === "yes").length,
      icon: Wifi,
      tone: "text-success",
    },
    {
      key: "pending",
      label: t("devices.stats.pending"),
      value: states.filter((s) => s.config !== "applied").length,
      icon: RefreshCw,
      tone: "text-warning",
    },
    {
      key: "sites",
      label: t("devices.stats.sites"),
      value: all.filter((p) => p.peer_type === "branch_office").length,
      icon: Building2,
      tone: "text-primary",
    },
  ];

  return (
    <div role="group" aria-label={t("devices.stats.label")} className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {tiles.map(({ key, label, value, icon: Icon, tone }) => {
        const active = filter === key;
        return (
          <button
            key={key}
            type="button"
            aria-pressed={active}
            aria-label={`${label}: ${value}`}
            onClick={() => onFilter(key)}
            className={cn(
              "flex items-center gap-3 rounded-m3-xl border px-4 py-3 text-left transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
              active ? "border-primary/60 bg-primary/10" : "border-outline-variant bg-surface-1 hover:bg-surface-2",
            )}
          >
            <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2", tone)}>
              <Icon className="size-5" aria-hidden />
            </span>
            <span className="min-w-0">
              <span className="block text-[22px] font-extrabold leading-none text-on-surface">{value}</span>
              <span className="mt-1.5 block truncate text-xs font-semibold text-on-surface-variant">{label}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
