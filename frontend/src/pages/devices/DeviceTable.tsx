import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Activity,
  Check,
  Download,
  KeyRound,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  ShieldX,
  Trash2,
  Users,
} from "lucide-react";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/contexts/AuthContext";
import { deviceState, formatAgo, type ConfigState, type Presence } from "@/lib/deviceState";
import { cn, formatBytes } from "@/lib/utils";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import type { PeerGroup } from "@/types/network";
import type { Peer, PeerStatus } from "@/types/peer";
import type { SyncItem } from "@/api/sync";
import { DeviceIcon } from "./DeviceIcon";
import { awaitsApproval, failsPosture, sessionExpired } from "./DeviceFilters";
import { OverlayBadge } from "@/pages/overlays/OverlaySelect";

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

/** Everything a row can do; DevicesPage owns the side effects. */
export type RowAction =
  | "config"
  | "edit"
  | "status"
  | "resetPassword"
  | "toggle"
  | "approve"
  | "reject"
  | "sync"
  | "syncRouter"
  | "regen"
  | "delete";

interface Props {
  peers: Peer[];
  groups: PeerGroup[];
  /** Live status from /dashboard/peers-status: public endpoint and traffic. */
  statuses: PeerStatus[];
  /** Sync overview: connection channel and route drift. */
  syncItems: SyncItem[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  onAction: (peer: Peer, action: RowAction) => void;
  now: number;
  /** Bulk selection (checkboxes). System peers can't be selected. */
  checked?: Set<number>;
  onCheck?: (ids: number[], on: boolean) => void;
}

function IconButton({
  label,
  onClick,
  children,
  tone,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
  tone?: "danger";
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className={cn(
        "flex size-9 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none",
        tone === "danger" && "hover:bg-danger/10 hover:text-danger",
      )}
    >
      {children}
    </button>
  );
}

/** Everything that does not fit in the Configuración cell. */
function RowMenu({ peer, sync, onAction }: { peer: Peer; sync: SyncItem | undefined; onAction: Props["onAction"] }) {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const pendingConfig = peer.sync_status !== "green";
  const name = peer.name;
  // A router is pushed over SSH; a plain device is downloaded and confirmed by hand.
  const isRouter = !!sync?.router;
  const pendingAction: RowAction = isRouter ? "syncRouter" : "sync";
  const pendingLabel = isRouter
    ? t("devices.actions.pendingRouter", { n: peer.config_revision })
    : t("devices.actions.pendingClient", { n: peer.config_revision });
  // Only an admin can reset the local account, and only a device that has one.
  const canResetPassword = !!user?.is_admin && !!peer.owner && peer.peer_type !== "branch_office";

  const waiting = awaitsApproval(peer);
  const items: Array<{ action: RowAction; label: string; icon: typeof Users; danger?: boolean; hidden?: boolean }> = [
    { action: "approve", label: `${t("devices.approval.approve")} ${name}`, icon: ShieldCheck, hidden: !waiting },
    { action: "reject", label: `${t("devices.approval.reject")} ${name}`, icon: ShieldX, danger: true, hidden: !waiting },
    { action: "edit", label: `${t("devices.detail.edit")} ${name}`, icon: Pencil },
    { action: "status", label: `${t("devices.actions.status")} ${name}`, icon: Activity },
    {
      action: "resetPassword",
      label: `${t("devices.actions.resetPassword")} ${name}`,
      icon: KeyRound,
      hidden: !canResetPassword,
    },
    { action: pendingAction, label: pendingLabel, icon: RefreshCw, hidden: !pendingConfig },
    { action: "regen", label: `${t("devices.detail.regenerate")} ${name}`, icon: RotateCcw, hidden: peer.key_source === "client" },
    { action: "delete", label: `${t("devices.detail.delete")} ${name}`, icon: Trash2, danger: true },
  ];

  return (
    <div className="relative flex items-center justify-end">
      <IconButton label={`${t("devices.actions.more")} ${name}`} onClick={() => setOpen((v) => !v)}>
        <MoreHorizontal className="size-4" aria-hidden />
      </IconButton>
      {open && (
        <>
          <button
            type="button"
            aria-label={t("devices.actions.closeMenu")}
            className="fixed inset-0 z-20 cursor-default"
            onClick={() => setOpen(false)}
          />
          <div
            role="menu"
            className="absolute right-0 z-30 mt-11 w-60 rounded-m3-lg border border-outline-variant bg-surface-1 p-1.5 shadow-2xl"
          >
            {items.filter((i) => !i.hidden).map(({ action, label, icon: Icon, danger }) => (
              <button
                key={action}
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  onAction(peer, action);
                }}
                className={cn(
                  "flex min-h-11 w-full items-center gap-2.5 rounded-m3-md px-3 text-left text-sm font-semibold hover:bg-surface-2",
                  danger ? "text-danger" : "text-on-surface",
                )}
              >
                <Icon className="size-4 shrink-0" aria-hidden />
                {label}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function channelBadge(item: SyncItem | undefined, t: (k: string) => string) {
  if (item?.router) {
    const label = item.router.vendor === "opnsense" ? t("devices.channel.opnsense") : t("devices.channel.mikrotik");
    return { label, className: "bg-success/15 text-success" };
  }
  if (item?.channel === "app") return { label: t("devices.channel.netloom"), className: "bg-primary/15 text-primary" };
  return { label: t("devices.channel.wireguard"), className: "bg-secondary-container text-on-secondary-container" };
}

function RoutesCell({ item }: { item: SyncItem | undefined }) {
  const { t } = useTranslation();
  if (!item) return <span className="text-xs text-muted-fg/70">—</span>;
  const missing = item.missing_routes ?? [];
  const extra = item.extra_routes ?? [];
  if (missing.length === 0 && extra.length === 0) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-success">
        <Check className="size-3.5" aria-hidden />
        {t("devices.routes.ok")}
      </span>
    );
  }
  return (
    <div className="flex flex-col gap-0.5">
      {missing.length > 0 && (
        <span className="text-[13px] font-semibold text-warning" title={missing.join(", ")}>
          {t("devices.routes.missing", { count: missing.length })}
        </span>
      )}
      {extra.length > 0 && (
        <span className="text-[13px] font-semibold text-danger" title={extra.join(", ")}>
          {t("devices.routes.extra", { count: extra.length })}
        </span>
      )}
    </div>
  );
}

export function DeviceTable({ peers, groups, statuses, syncItems, selectedId, onSelect, onAction, now, checked, onCheck }: Props) {
  const { t } = useTranslation();
  const phone = useMediaQuery(PHONE_QUERY);
  const selectable = peers.filter((p) => !p.is_system).map((p) => p.id);
  const allOn = !!checked && selectable.length > 0 && selectable.every((id) => checked.has(id));
  const someOn = !!checked && selectable.some((id) => checked.has(id));
  const box = "size-5 cursor-pointer accent-[var(--md-primary)]";

  if (phone) {
    // Phones: one card per device instead of a 1,100px-wide table.
    return (
      <ul className="flex flex-col divide-y divide-surface-2" aria-label={t("devices.cardsLabel")}>
        {peers.map((p) => {
          const s = deviceState(p, now);
          return (
            <li key={p.id} className="flex items-center gap-3 px-4 py-3">
              {onCheck && !p.is_system && (
                <input
                  type="checkbox"
                  className={box}
                  checked={!!checked?.has(p.id)}
                  onChange={(e) => onCheck([p.id], e.target.checked)}
                  aria-label={t("devices.bulk.select", { name: p.name })}
                />
              )}
              <button
                type="button"
                onClick={() => onSelect(p.id)}
                className="flex min-h-11 min-w-0 flex-1 items-center gap-3 text-left"
              >
                <span className="flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2 text-on-surface-variant">
                  <DeviceIcon peer={p} className="size-5" />
                </span>
                <span className="min-w-0">
                  <span className="block truncate font-semibold text-on-surface">{p.name}</span>
                  <span className="block truncate font-mono text-xs text-on-surface-variant">
                    {p.assigned_ip.split("/")[0]} · {t(`devices.tunnelState.${s.tunnel}`)}
                  </span>
                </span>
              </button>
              <Switch
                checked={p.is_enabled}
                onCheckedChange={() => onAction(p, "toggle")}
                aria-label={`${p.is_enabled ? t("devices.detail.disable") : t("devices.detail.enable")} ${p.name}`}
              />
            </li>
          );
        })}
      </ul>
    );
  }
  const groupName = new Map(groups.map((g) => [g.id, g.name]));
  const statusById = new Map(statuses.map((s) => [s.id, s]));
  const syncByPeer = new Map(syncItems.map((s) => [s.peer_id, s]));
  const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[1120px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-outline-variant">
            {onCheck && (
              <th scope="col" className="w-10 pl-5">
                <input
                  type="checkbox"
                  className={box}
                  checked={allOn}
                  ref={(el) => {
                    if (el) el.indeterminate = someOn && !allOn;
                  }}
                  onChange={(e) => onCheck(selectable, e.target.checked)}
                  aria-label={t("devices.bulk.selectAll")}
                />
              </th>
            )}
            <th scope="col" className={cn(th, onCheck ? "pl-2" : "pl-5")}>{t("devices.col.device")}</th>
            <th scope="col" className={th}>{t("devices.col.ip")}</th>
            <th scope="col" className={th}>{t("devices.col.network")}</th>
            <th scope="col" className={th}>{t("devices.col.groups")}</th>
            <th scope="col" className={th}>{t("devices.col.connection")}</th>
            <th scope="col" className={th}>{t("devices.col.routes")}</th>
            <th scope="col" className={cn(th, "pr-5 text-right")}>{t("devices.col.config")}</th>
          </tr>
        </thead>
        <tbody>
          {peers.map((p) => {
            const s = deviceState(p, now);
            const status = statusById.get(p.id);
            const sync = syncByPeer.get(p.id);
            const names = p.group_ids.map((id) => groupName.get(id)).filter(Boolean) as string[];
            const active = p.id === selectedId;
            const who = p.peer_type === "branch_office" ? t("devices.site") : (p.owner ?? t("devices.noOwner"));
            const traffic = status && (status.rx_bytes > 0 || status.tx_bytes > 0);
            const channel = channelBadge(sync, t);
            const isSite = p.peer_type === "branch_office";
            return (
              <tr
                key={p.id}
                className={cn(
                  "group border-t border-surface-2 transition-colors",
                  active ? "bg-surface-2 shadow-[inset_3px_0_0_var(--md-primary)]" : "hover:bg-surface-2/60",
                )}
              >
                {onCheck && (
                  <td className="w-10 pl-5">
                    {!p.is_system && (
                      <input
                        type="checkbox"
                        className={box}
                        checked={!!checked?.has(p.id)}
                        onChange={(e) => onCheck([p.id], e.target.checked)}
                        aria-label={t("devices.bulk.select", { name: p.name })}
                      />
                    )}
                  </td>
                )}
                {/* ── Equipo ── */}
                <td className={cn("py-2.5 pr-3", onCheck ? "pl-2" : "pl-5")}>
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => onSelect(p.id)}
                      aria-pressed={active}
                      aria-label={`Ver ficha de ${p.name}`}
                      className="flex min-h-11 min-w-0 flex-1 items-center gap-3 rounded-m3-sm text-left focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                    >
                      <span className="relative flex size-10 shrink-0 items-center justify-center rounded-m3-md bg-surface-2 text-on-surface-variant">
                        <DeviceIcon peer={p} className="size-5" />
                        <span
                          className={cn(
                            "absolute -right-0.5 -bottom-0.5 size-2.5 rounded-full ring-2 ring-surface-1",
                            PRESENCE_DOT[s.tunnel],
                          )}
                          aria-hidden
                        />
                      </span>
                      <span className="min-w-0">
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span
                            className={cn(
                              "truncate font-bold text-on-surface",
                              !p.is_enabled && "line-through opacity-70",
                            )}
                          >
                            {p.name}
                          </span>
                          {isSite && (
                            <span className="shrink-0 rounded-full bg-secondary-container px-2 py-0.5 text-[10px] font-bold text-on-secondary-container">
                              {t("devices.site")}
                            </span>
                          )}
                          {sessionExpired(p) && (
                            <span className="shrink-0 rounded-full bg-danger/15 px-2 py-0.5 text-[10px] font-bold text-danger">
                              {t("devices.session.expired")}
                            </span>
                          )}
                          {failsPosture(p) && (
                            <span className="shrink-0 rounded-full bg-danger/15 px-2 py-0.5 text-[10px] font-bold text-danger">
                              {p.posture_quarantined ? t("devices.posture.quarantined") : t("devices.posture.failing")}
                            </span>
                          )}
                          {awaitsApproval(p) ? (
                            <span className="shrink-0 rounded-full bg-warning/15 px-2 py-0.5 text-[10px] font-bold text-warning">
                              {t("devices.approval.badge")}
                            </span>
                          ) : (
                            !p.is_enabled && (
                              <span className="shrink-0 rounded-full bg-warning/15 px-2 py-0.5 text-[10px] font-bold text-warning">
                                {t("devices.suspended")}
                              </span>
                            )
                          )}
                        </span>
                        <span className="block truncate text-xs text-muted-fg">
                          {who}
                          {p.os ? ` · ${p.os}` : ""}
                        </span>
                        <span className="block truncate text-[11px] text-muted-fg/80">
                          {t("devices.lastSeen")}: {formatAgo(s.lastSeenAgoS, t)}
                        </span>
                      </span>
                    </button>
                    <span
                      className={cn("shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold", CONFIG_PILL[s.config])}
                      title={p.sync_message}
                    >
                      {t(`devices.config.${s.config}`)}
                    </span>
                  </div>
                </td>

                {/* ── IP ── */}
                <td className="px-3">
                  <span className="block font-mono text-[13px] text-on-surface">{p.assigned_ip.split("/")[0]}</span>
                  <OverlayBadge name={p.overlay_name} />
                  {status?.endpoint && (
                    <span
                      className="mt-0.5 block max-w-[150px] truncate font-mono text-[11px] text-muted-fg"
                      title={status.endpoint}
                    >
                      {t("devices.endpoint")} {status.endpoint}
                    </span>
                  )}
                </td>

                {/* ── Red ── */}
                <td className="px-3">
                  {p.remote_subnets.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {p.remote_subnets.map((subnet) => (
                        <span
                          key={subnet}
                          className="rounded-full border border-outline-variant px-2 py-0.5 font-mono text-[10px] text-on-surface-variant"
                        >
                          {subnet}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="text-xs text-muted-fg/70">—</span>
                  )}
                  {traffic && (
                    <span className="mt-0.5 block text-[11px] text-muted-fg">
                      ↓ {formatBytes(status!.rx_bytes)} · ↑ {formatBytes(status!.tx_bytes)}
                    </span>
                  )}
                </td>

                {/* ── Grupos ── */}
                <td className="px-3">
                  <div className="flex flex-wrap gap-1">
                    {names.slice(0, 2).map((n) => (
                      <span key={n} className="rounded-full bg-secondary-container px-2.5 py-1 text-xs font-semibold text-on-secondary-container">{n}</span>
                    ))}
                    {names.length > 2 && <span className="px-1 text-xs text-muted-fg">+{names.length - 2}</span>}
                  </div>
                </td>

                {/* ── Conexión ── */}
                <td className="px-3">
                  <span className={cn("inline-flex rounded-full px-2.5 py-1 text-[11px] font-bold", channel.className)}>
                    {channel.label}
                  </span>
                  <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted-fg">
                    <span className={cn("size-2 rounded-full", PRESENCE_DOT[s.tunnel])} aria-hidden />
                    {s.tunnel === "yes" ? t("devices.tunnelState.yes") : formatAgo(s.handshakeAgoS, t)}
                  </span>
                </td>

                {/* ── Rutas ── */}
                <td className="px-3">
                  <RoutesCell item={sync} />
                </td>

                {/* ── Configuración: un solo acceso, el popup reparte QR / .conf / comandos ── */}
                <td className="py-2.5 pr-5 pl-3">
                  <div className="flex items-center justify-end gap-0.5">
                    {p.key_source === "client" ? (
                      <span
                        role="img"
                        aria-label={`${t("devices.detail.keyClient")}: ${p.name}`}
                        title={t("devices.detail.keyClientHint")}
                        className="grid size-9 place-items-center text-on-surface-variant"
                      >
                        <KeyRound className="size-4" aria-hidden />
                      </span>
                    ) : (
                      <IconButton label={`${t("devices.detail.download")} ${p.name}`} onClick={() => onAction(p, "config")}>
                        <Download className="size-4" aria-hidden />
                      </IconButton>
                    )}
                    <span className="mx-1 h-6 w-px bg-outline-variant/60" aria-hidden />
                    <Switch
                      checked={p.is_enabled}
                      onCheckedChange={() => onAction(p, "toggle")}
                      aria-label={`${p.is_enabled ? t("devices.detail.disable") : t("devices.detail.enable")} ${p.name}`}
                      className="data-[state=checked]:bg-success"
                    />
                    <RowMenu peer={p} sync={sync} onAction={onAction} />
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
