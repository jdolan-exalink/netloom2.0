import { Globe, Trash2, UserPlus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { PeerGroup } from "@/types/network";

export type GroupRowAction = "members" | "assignNetwork" | "delete";

interface Props {
  groups: PeerGroup[];
  selectedId: number | null;
  onSelect: (group: PeerGroup) => void;
  onAction: (group: PeerGroup, action: GroupRowAction) => void;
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

export function GroupsTable({ groups, selectedId, onSelect, onAction }: Props) {
  const { t } = useTranslation();
  const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[680px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-outline-variant">
            <th scope="col" className={cn(th, "pl-5")}>{t("groupsPage.table.group")}</th>
            <th scope="col" className={th}>{t("groupsPage.table.devices")}</th>
            <th scope="col" className={cn(th, "pr-5 text-right")}>{t("groupsPage.table.actions")}</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((group) => {
            const active = group.id === selectedId;
            const empty = group.member_count === 0;
            return (
              <tr
                key={group.id}
                className={cn(
                  "group border-t border-surface-2 transition-colors",
                  active ? "bg-surface-2 shadow-[inset_3px_0_0_var(--md-primary)]" : "hover:bg-surface-2/60",
                )}
              >
                <td className="py-2.5 pr-3 pl-5">
                  <button
                    type="button"
                    onClick={() => onSelect(group)}
                    aria-pressed={active}
                    aria-label={t("groupsPage.table.view", { name: group.name })}
                    className="flex min-h-11 items-center gap-3 rounded-m3-sm text-left focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                  >
                    <span
                      className={cn(
                        "flex size-10 shrink-0 items-center justify-center rounded-m3-md text-xs font-extrabold uppercase",
                        group.name === "All" ? "bg-primary/15 text-primary" : "bg-surface-2 text-on-surface-variant",
                      )}
                    >
                      {group.name.slice(0, 2)}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate font-bold text-on-surface">{group.name}</span>
                      <span className="block truncate text-xs text-muted-fg">
                        {group.description ?? (group.member_count === 0 ? t("groupsPage.table.noDevicesYet") : t("groupsPage.table.accessProfile"))}
                      </span>
                    </span>
                  </button>
                </td>

                <td className="px-3">
                  <span
                    className={cn(
                      "inline-flex rounded-full px-2.5 py-1 text-xs font-bold",
                      empty ? "bg-warning/15 text-warning" : "bg-secondary-container text-on-secondary-container",
                    )}
                  >
                    {t("groupsPage.memberCount", { count: group.member_count })}
                  </span>
                </td>

                <td className="py-2.5 pr-5 pl-3">
                  <div className="flex items-center justify-end gap-0.5">
                    <IconButton
                      label={t("groupsPage.table.addDevices", { name: group.name })}
                      onClick={() => onAction(group, "members")}
                    >
                      <UserPlus className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton label={t("groupsPage.table.assignNetwork", { name: group.name })} onClick={() => onAction(group, "assignNetwork")}>
                      <Globe className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton
                      label={t("groupsPage.table.delete", { name: group.name })}
                      onClick={() => onAction(group, "delete")}
                      tone="danger"
                    >
                      <Trash2 className="size-4" aria-hidden />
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
