import { Layers, Network, Users, UserX, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { Network as NetworkType, PeerGroup } from "@/types/network";

export type GroupFilter = "all" | "with" | "empty";

interface Props {
  groups: PeerGroup[];
  networks: NetworkType[];
  filter: GroupFilter;
  onFilter: (f: GroupFilter) => void;
}

interface Tile {
  key: GroupFilter | "networks";
  label: string;
  value: number;
  icon: LucideIcon;
  tone: string;
  filterable: boolean;
}

/** Headline numbers; the first three double as one-click filters. */
export function GroupsStats({ groups, networks, filter, onFilter }: Props) {
  const { t } = useTranslation();
  const tiles: Tile[] = [
    { key: "all", label: t("groupsPage.stats.groups"), value: groups.length, icon: Layers, tone: "text-on-surface", filterable: true },
    {
      key: "with",
      label: t("groupsPage.filters.with"),
      value: groups.filter((g) => g.member_count > 0).length,
      icon: Users,
      tone: "text-primary",
      filterable: true,
    },
    {
      key: "empty",
      label: t("groupsPage.filters.empty"),
      value: groups.filter((g) => g.member_count === 0).length,
      icon: UserX,
      tone: "text-warning",
      filterable: true,
    },
    { key: "networks", label: t("groupsPage.stats.networks"), value: networks.length, icon: Network, tone: "text-success", filterable: false },
  ];

  return (
    <div role="group" aria-label={t("groupsPage.stats.label")} className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {tiles.map((tile) => {
        const active = tile.filterable && filter === tile.key;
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
          tile.filterable && "hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
        );

        if (!tile.filterable) {
          return (
            <div key={tile.key} className={className} aria-label={`${tile.label}: ${tile.value}`}>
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
            onClick={() => onFilter(tile.key as GroupFilter)}
            className={className}
          >
            {body}
          </button>
        );
      })}
    </div>
  );
}
