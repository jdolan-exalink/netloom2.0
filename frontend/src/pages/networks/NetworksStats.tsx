import { Building2, Globe, Layers, Network as NetworkIcon, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { Network } from "@/types/network";

export type NetworkFilter = "all" | "lan" | "vpn";

interface Props {
  networks: Network[];
  filter: NetworkFilter;
  onFilter: (f: NetworkFilter) => void;
}

interface Tile {
  key: NetworkFilter;
  label: string;
  value: number;
  icon: LucideIcon;
  tone: string;
}

/** Headline numbers that double as one-click filters. */
export function NetworksStats({ networks, filter, onFilter }: Props) {
  const { t } = useTranslation();
  const tiles: Tile[] = [
    { key: "all", label: t("sites.stats.networks"), value: networks.length, icon: Layers, tone: "text-on-surface" },
    { key: "lan", label: "LAN", value: networks.filter((n) => n.network_type === "lan").length, icon: Building2, tone: "text-primary" },
    { key: "vpn", label: "VPN", value: networks.filter((n) => n.network_type === "vpn").length, icon: Globe, tone: "text-success" },
    { key: "all", label: t("sites.stats.devicesWithAccess"), value: networks.reduce((sum, n) => sum + n.peer_count, 0), icon: NetworkIcon, tone: "text-warning" },
  ];

  return (
    <div role="group" aria-label={t("sites.stats.label")} className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {tiles.map((tile, index) => {
        const filterable = index < 3;
        const active = filterable && filter === tile.key;
        const body = (
          <>
            <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2", tile.tone)}>
              <tile.icon className="size-5" aria-hidden />
            </span>
            <span className="min-w-0">
              <span className="block text-[22px] font-extrabold leading-none text-on-surface">{tile.value}</span>
              <span className="mt-1.5 block truncate text-xs font-semibold text-on-surface-variant">{tile.label}</span>
            </span>
          </>
        );
        const className = cn(
          "flex items-center gap-3 rounded-m3-xl border px-4 py-3 text-left transition-colors",
          active ? "border-primary/60 bg-primary/10" : "border-outline-variant bg-surface-1",
          filterable && "hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
        );

        if (!filterable) {
          return (
            <div key={`${tile.label}-${index}`} className={className} aria-label={`${tile.label}: ${tile.value}`}>
              {body}
            </div>
          );
        }
        return (
          <button
            key={tile.key}
            type="button"
            aria-pressed={active}
            aria-label={`${tile.label}: ${tile.value}`}
            onClick={() => onFilter(tile.key)}
            className={className}
          >
            {body}
          </button>
        );
      })}
    </div>
  );
}
