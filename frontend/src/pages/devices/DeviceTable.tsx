import { useTranslation } from "react-i18next";
import { deviceState, formatAgo, type ConfigState, type Presence } from "@/lib/deviceState";
import { cn } from "@/lib/utils";
import type { PeerGroup } from "@/types/network";
import type { Peer } from "@/types/peer";
import { DeviceIcon } from "./DeviceIcon";

export const PRESENCE_DOT: Record<Presence, string> = {
  yes: "bg-success",
  no: "bg-outline",
  never: "bg-outline-variant",
  na: "bg-outline-variant",
};

export const CONFIG_PILL: Record<ConfigState, string> = {
  applied: "bg-success/15 text-success",
  pending: "bg-warning/15 text-warning",
  error: "bg-danger/15 text-danger",
};

interface Props {
  peers: Peer[];
  groups: PeerGroup[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  now: number;
}

export function DeviceTable({ peers, groups, selectedId, onSelect, now }: Props) {
  const { t } = useTranslation();
  const groupName = new Map(groups.map((g) => [g.id, g.name]));
  const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[680px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-outline-variant">
            <th scope="col" className={cn(th, "pl-5")}>{t("devices.col.device")}</th>
            <th scope="col" className={th}>{t("devices.col.ip")}</th>
            <th scope="col" className={th}>{t("devices.col.groups")}</th>
            <th scope="col" className={th}>{t("devices.col.tunnel")}</th>
            <th scope="col" className={cn(th, "pr-5")}>{t("devices.col.config")}</th>
          </tr>
        </thead>
        <tbody>
          {peers.map((p) => {
            const s = deviceState(p, now);
            const names = p.group_ids.map((id) => groupName.get(id)).filter(Boolean) as string[];
            const active = p.id === selectedId;
            const who = p.peer_type === "branch_office" ? t("devices.site") : (p.owner ?? t("devices.noOwner"));
            return (
              <tr
                key={p.id}
                className={cn("border-t border-surface-2", active && "bg-surface-2 shadow-[inset_3px_0_0_var(--md-primary)]")}
              >
                <td className="py-2.5 pr-3 pl-5">
                  <button
                    type="button"
                    onClick={() => onSelect(p.id)}
                    aria-pressed={active}
                    className="flex min-h-11 items-center gap-3 rounded-m3-sm text-left focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                  >
                    <span className="flex size-9 shrink-0 items-center justify-center rounded-m3-md bg-surface-2 text-on-surface-variant">
                      <DeviceIcon peer={p} className="size-[18px]" />
                    </span>
                    <span className="min-w-0">
                      <span className={cn("block truncate font-bold text-on-surface", !p.is_enabled && "line-through opacity-70")}>{p.name}</span>
                      <span className="block truncate text-xs text-muted-fg">
                        {who}
                        {p.os ? ` · ${p.os}` : ""}
                      </span>
                    </span>
                  </button>
                </td>
                <td className="px-3 font-mono text-[13px] text-on-surface-variant">{p.assigned_ip.split("/")[0]}</td>
                <td className="px-3">
                  <div className="flex flex-wrap gap-1">
                    {names.slice(0, 2).map((n) => (
                      <span key={n} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">{n}</span>
                    ))}
                    {names.length > 2 && <span className="px-1 text-xs text-muted-fg">+{names.length - 2}</span>}
                  </div>
                </td>
                <td className="px-3">
                  <span className="inline-flex items-center gap-2 text-[13px] font-semibold text-on-surface">
                    <span className={cn("size-2.5 rounded-full", PRESENCE_DOT[s.tunnel])} aria-hidden />
                    {s.tunnel === "yes" ? t("devices.tunnelState.yes") : formatAgo(s.handshakeAgoS, t)}
                  </span>
                </td>
                <td className="py-2.5 pr-5 pl-3">
                  <span className={cn("inline-flex rounded-full px-2.5 py-1 text-xs font-bold", CONFIG_PILL[s.config])}>
                    {t(`devices.config.${s.config}`)}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
