import { ShieldCheck, UserCheck, Users, UserX, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { UserDetail } from "@/api/users";
import type { UserFilter } from "./UsersFilters";

interface Props {
  users: UserDetail[];
  filter: UserFilter;
  onFilter: (f: UserFilter) => void;
}

interface Tile {
  key: UserFilter;
  label: string;
  value: number;
  icon: LucideIcon;
  tone: string;
}

/** Headline numbers that double as one-click filters. */
export function UsersStats({ users, filter, onFilter }: Props) {
  const { t } = useTranslation();
  const active = users.filter((u) => u.is_active).length;
  const tiles: Tile[] = [
    { key: "all", label: t("people.title"), value: users.length, icon: Users, tone: "text-on-surface" },
    { key: "active", label: t("people.filters.active"), value: active, icon: UserCheck, tone: "text-success" },
    { key: "disabled", label: t("people.filters.disabled"), value: users.length - active, icon: UserX, tone: "text-warning" },
    { key: "admins", label: t("people.filters.admins"), value: users.filter((u) => u.is_admin).length, icon: ShieldCheck, tone: "text-primary" },
  ];

  return (
    <div role="group" aria-label={t("people.stats.label")} className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {tiles.map(({ key, label, value, icon: Icon, tone }) => {
        const activeTile = filter === key;
        return (
          <button
            key={key}
            type="button"
            aria-pressed={activeTile}
            aria-label={t("people.stats.tile", { label, value })}
            onClick={() => onFilter(key)}
            className={cn(
              "flex items-center gap-3 rounded-m3-xl border px-4 py-3 text-left transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
              activeTile ? "border-primary/60 bg-primary/10" : "border-outline-variant bg-surface-1 hover:bg-surface-2",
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
