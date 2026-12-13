import { Globe, KeyRound, Pencil, Power, ShieldCheck, Users } from "lucide-react";
import { useTranslation } from "react-i18next";
import { roleOf } from "@/lib/roles";
import { cn } from "@/lib/utils";
import type { UserDetail } from "@/api/users";
import { formatDate } from "./format";

/** Everything a row can do; UsersPage owns the side effects. */
export type UserRowAction = "open" | "edit" | "reset" | "groups" | "networks" | "toggle";

interface Props {
  users: UserDetail[];
  selectedId: number | null;
  onSelect: (user: UserDetail, tab?: "resumen" | "cuenta") => void;
  onAction: (user: UserDetail, action: UserRowAction) => void;
  /** Organization column: only when a superadmin manages more than one. */
  showOrg?: boolean;
}

function IconButton({ label, onClick, children, tone, disabled }: { label: string; onClick: () => void; children: React.ReactNode; tone?: "danger"; disabled?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "flex size-9 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent",
        tone === "danger" && "hover:bg-danger/10 hover:text-danger",
      )}
    >
      {children}
    </button>
  );
}

export function UsersTable({ users, selectedId, onSelect, onAction, showOrg = false }: Props) {
  const { t } = useTranslation();
  const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[860px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-outline-variant">
            <th scope="col" className={cn(th, "pl-5")}>{t("people.table.person")}</th>
            {showOrg && <th scope="col" className={th}>{t("organizations.column")}</th>}
            <th scope="col" className={th}>{t("people.table.status")}</th>
            <th scope="col" className={th}>{t("people.table.role")}</th>
            <th scope="col" className={th}>{t("people.table.groups")}</th>
            <th scope="col" className={th}>{t("people.table.lastSeen")}</th>
            <th scope="col" className={cn(th, "pr-5 text-right")}>{t("people.table.actions")}</th>
          </tr>
        </thead>
        <tbody>
          {users.map((user) => {
            const active = user.id === selectedId;
            const names = user.groups.map((g) => g.name);
            return (
              <tr
                key={user.id}
                className={cn(
                  "group border-t border-surface-2 transition-colors",
                  active ? "bg-surface-2 shadow-[inset_3px_0_0_var(--md-primary)]" : "hover:bg-surface-2/60",
                )}
              >
                <td className="py-2.5 pr-3 pl-5">
                  <button
                    type="button"
                    onClick={() => onSelect(user)}
                    aria-pressed={active}
                    aria-label={t("people.table.viewProfile", { name: user.username })}
                    className="flex min-h-11 items-center gap-3 rounded-m3-sm text-left focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                  >
                    <span
                      className={cn(
                        "flex size-10 shrink-0 items-center justify-center rounded-full text-sm font-extrabold",
                        user.is_active ? "bg-primary/15 text-primary" : "bg-surface-2 text-on-surface-variant",
                      )}
                    >
                      {user.username.slice(0, 1).toUpperCase()}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate font-bold text-on-surface">{user.username}</span>
                      <span className="block truncate text-xs text-muted-fg">{user.email || t("people.noEmail")}</span>
                    </span>
                  </button>
                </td>

                {showOrg && (
                  <td className="px-3 text-[13px] text-on-surface-variant">{user.org_name ?? "—"}</td>
                )}
                <td className="px-3">
                  <span
                    className={cn(
                      "inline-flex rounded-full px-2.5 py-1 text-xs font-bold",
                      user.is_active ? "bg-success/15 text-success" : "bg-warning/15 text-warning",
                    )}
                  >
                    {user.is_active ? t("people.active") : t("people.disabled")}
                  </span>
                  {user.must_change_password && (
                    <span className="mt-0.5 block text-[11px] text-muted-fg">{t("people.table.mustChangePassword")}</span>
                  )}
                </td>

                <td className="px-3">
                  {user.is_admin ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-secondary-container px-2.5 py-1 text-xs font-bold text-on-secondary-container">
                      <ShieldCheck className="size-3" aria-hidden />
                      {roleOf(user) === "admin" ? t("people.admin") : t(`security.roles.${roleOf(user)}`)}
                    </span>
                  ) : (
                    <span className="text-[13px] text-on-surface-variant">{t("people.table.user")}</span>
                  )}
                </td>

                <td className="px-3">
                  <div className="flex flex-wrap gap-1">
                    {names.slice(0, 2).map((n) => (
                      <span key={n} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">
                        {n}
                      </span>
                    ))}
                    {names.length > 2 && <span className="px-1 text-xs text-muted-fg">+{names.length - 2}</span>}
                    {names.length === 0 && <span className="text-xs text-muted-fg/70">—</span>}
                  </div>
                </td>

                <td className="px-3 text-[13px] text-on-surface-variant">{formatDate(user.last_login_at)}</td>

                <td className="py-2.5 pr-5 pl-3">
                  <div className="flex items-center justify-end gap-0.5">
                    <IconButton label={t("people.table.edit", { name: user.username })} onClick={() => onAction(user, "edit")}>
                      <Pencil className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton label={t("people.table.resetPassword", { name: user.username })} onClick={() => onAction(user, "reset")}>
                      <KeyRound className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton label={t("people.table.groupsOf", { name: user.username })} onClick={() => onAction(user, "groups")}>
                      <Users className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton label={t("people.table.networksOf", { name: user.username })} onClick={() => onAction(user, "networks")}>
                      <Globe className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton
                      label={t(user.is_active ? "people.table.deactivate" : "people.table.activate", { name: user.username })}
                      onClick={() => onAction(user, "toggle")}
                      tone={user.is_active ? "danger" : undefined}
                      disabled={user.username === "admin"}
                    >
                      <Power className={cn("size-4", user.is_active ? "" : "text-success")} aria-hidden />
                    </IconButton>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
