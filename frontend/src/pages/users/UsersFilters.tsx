import { Search } from "lucide-react";
import i18n from "i18next";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { UserDetail } from "@/api/users";

export type UserFilter = "all" | "active" | "disabled" | "admins";
export const USER_FILTERS: UserFilter[] = ["all", "active", "disabled", "admins"];

const LABEL_KEYS: Record<UserFilter, string> = {
  all: "people.filters.all",
  active: "people.filters.active",
  disabled: "people.filters.disabled",
  admins: "people.filters.admins",
};

export function filterLabel(filter: UserFilter): string {
  return i18n.t(LABEL_KEYS[filter]);
}

/** Client-side search + status filter; the list is already loaded with its groups. */
export function filterUsers(users: UserDetail[], query: string, filter: UserFilter): UserDetail[] {
  const q = query.trim().toLowerCase();
  return users.filter((u) => {
    if (filter === "active" && !u.is_active) return false;
    if (filter === "disabled" && u.is_active) return false;
    if (filter === "admins" && !u.is_admin) return false;
    if (!q) return true;
    return [u.username, u.email].filter(Boolean).some((v) => String(v).toLowerCase().includes(q));
  });
}

export interface FilterCounts {
  active: number;
  disabled: number;
  admins: number;
}

interface Props {
  counts: FilterCounts;
  query: string;
  onQuery: (q: string) => void;
  filter: UserFilter;
  onFilter: (f: UserFilter) => void;
}

export function UsersFilters({ counts, query, onQuery, filter, onFilter }: Props) {
  const { t } = useTranslation();
  const values: Record<UserFilter, number> = {
    all: counts.active + counts.disabled,
    ...counts,
  };
  return (
    <div className="flex flex-wrap items-center gap-2.5">
      <label className="relative flex min-w-0 flex-[1_1_260px] items-center sm:max-w-sm">
        <span className="sr-only">{t("people.filters.search")}</span>
        <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
        <input
          type="search"
          aria-label={t("people.filters.search")}
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          placeholder={t("people.filters.searchPlaceholder")}
          className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
        />
      </label>
      <div role="group" aria-label={t("people.filters.label")} className="flex flex-wrap gap-2">
        {USER_FILTERS.map((f) => {
          const active = f === filter;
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
              {t(LABEL_KEYS[f])}
              <span className="font-mono text-xs opacity-80">{values[f]}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
