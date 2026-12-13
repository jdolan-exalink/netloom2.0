import { useTranslation } from "react-i18next";
import { ArrowDown, ArrowUp, Check, CircleAlert } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { deviceState, formatAgo, type Presence } from "@/lib/deviceState";
import { cn, formatBytes } from "@/lib/utils";
import { STATE_LABEL, STATE_VARIANT } from "@/pages/sync/labels";
import type { SyncItem } from "@/api/sync";
import type { Peer, PeerStatus } from "@/types/peer";

const TONE: Record<Presence, string> = {
  yes: "text-success",
  no: "text-on-surface-variant",
  never: "text-on-surface-variant",
  na: "text-on-surface-variant",
};

function Tile({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: string }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <div className="text-[11px] font-bold text-muted-fg">{label}</div>
      <div className={cn("mt-1 text-sm font-extrabold", tone ?? "text-on-surface")}>{value}</div>
      {sub && <div className="mt-0.5 truncate text-[11px] text-muted-fg">{sub}</div>}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 border-t border-outline-variant px-3.5 py-2.5 first:border-t-0">
      <dt className="text-xs font-semibold text-muted-fg">{label}</dt>
      <dd className="min-w-0 text-right text-[13px] font-semibold text-on-surface">{children}</dd>
    </div>
  );
}

/** Connection and traffic of one device, in its own popup: nothing to edit, only to read. */
export function StatusDialog({
  peer,
  status,
  syncItem,
  now,
  open,
  onOpenChange,
}: {
  peer: Peer | null;
  status?: PeerStatus;
  syncItem?: SyncItem | null;
  now: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  if (!peer) return null;

  const s = deviceState(peer, now);
  const traffic = status ? status.rx_bytes + status.tx_bytes : 0;
  const isSite = peer.peer_type === "branch_office";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("devices.status.title", { name: peer.name })}</DialogTitle>
          <DialogDescription>{t("devices.status.description")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-3 gap-2">
            <Tile
              label={t("devices.status.tunnel")}
              value={t(`devices.tunnelState.${s.tunnel}`)}
              sub={s.handshakeAgoS === null ? undefined : formatAgo(s.handshakeAgoS, t)}
              tone={TONE[s.tunnel]}
            />
            <Tile
              label={t("devices.status.client")}
              value={t(`devices.presence.${s.connected}`)}
              sub={s.lastSeenAgoS === null ? undefined : formatAgo(s.lastSeenAgoS, t)}
              tone={TONE[s.connected]}
            />
            <Tile
              label={t("devices.status.config")}
              value={t(`devices.config.${s.config}`)}
              sub={t("devices.detail.revision", { n: peer.config_revision })}
              tone={s.config === "applied" ? "text-success" : s.config === "error" ? "text-danger" : "text-warning"}
            />
          </div>

          <div className="rounded-m3-lg border border-outline-variant bg-surface">
            <div className="grid grid-cols-2 gap-2 p-3">
              <div className="rounded-m3-md bg-surface-2 p-3">
                <div className="flex items-center gap-1.5 text-[11px] font-bold text-muted-fg">
                  <ArrowDown className="size-3 text-success" aria-hidden />
                  {t("devices.status.down")}
                </div>
                <div className="mt-1 font-mono text-sm font-extrabold text-on-surface">
                  {formatBytes(status?.rx_bytes ?? 0)}
                </div>
              </div>
              <div className="rounded-m3-md bg-surface-2 p-3">
                <div className="flex items-center gap-1.5 text-[11px] font-bold text-muted-fg">
                  <ArrowUp className="size-3 text-primary" aria-hidden />
                  {t("devices.status.up")}
                </div>
                <div className="mt-1 font-mono text-sm font-extrabold text-on-surface">
                  {formatBytes(status?.tx_bytes ?? 0)}
                </div>
              </div>
            </div>
            <p className="border-t border-outline-variant px-3.5 py-2 text-[11px] text-muted-fg">
              {traffic === 0
                ? t("devices.status.noTraffic")
                : t("devices.status.trafficTotal", { total: formatBytes(traffic) })}
            </p>

            <dl className="border-t border-outline-variant">
              <Row label={t("devices.status.endpoint")}>
                {status?.endpoint ? (
                  <span className="font-mono">{status.endpoint}</span>
                ) : (
                  <span className="text-muted-fg">—</span>
                )}
              </Row>
              <Row label={t("devices.status.ip")}>
                <span className="font-mono">{peer.assigned_ip.split("/")[0]}</span>
              </Row>
              {!isSite && (
                <Row label={t("devices.status.lastSeen")}>
                  {s.lastSeenAgoS === null
                    ? t("devices.detail.never")
                    : formatAgo(s.lastSeenAgoS, t)}
                </Row>
              )}
              <Row label={t("devices.status.channel")}>
                <span
                  className={cn(
                    "inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-bold",
                    syncItem?.router
                      ? "bg-success/15 text-success"
                      : syncItem?.channel === "app"
                        ? "bg-primary/15 text-primary"
                        : "bg-secondary-container text-on-secondary-container",
                  )}
                >
                  {syncItem?.router
                    ? syncItem.router.vendor === "opnsense"
                      ? t("devices.channel.opnsense")
                      : t("devices.channel.mikrotik")
                    : syncItem?.channel === "app"
                      ? t("devices.channel.netloom")
                      : t("devices.channel.wireguard")}
                </span>
              </Row>
              {syncItem && (
                <Row label={t("devices.status.routes")}>
                  <span className="inline-flex flex-wrap items-center justify-end gap-1.5">
                    <Badge variant={STATE_VARIANT[syncItem.state]}>{STATE_LABEL[syncItem.state]}</Badge>
                    {(syncItem.missing_routes?.length ?? 0) + (syncItem.extra_routes?.length ?? 0) > 0 ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-bold text-warning">
                        <CircleAlert className="size-3.5" aria-hidden />
                        {t("devices.status.routeDiff", {
                          n: (syncItem.missing_routes?.length ?? 0) + (syncItem.extra_routes?.length ?? 0),
                        })}
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] font-bold text-success">
                        <Check className="size-3.5" aria-hidden />
                        {t("devices.routes.ok")}
                      </span>
                    )}
                  </span>
                </Row>
              )}
              <Row label={t("devices.status.lastDownload")}>
                {peer.last_config_downloaded_at
                  ? formatAgo(
                      Math.max(0, Math.round((now - Date.parse(peer.last_config_downloaded_at)) / 1000)),
                      t,
                    )
                  : t("devices.detail.never")}
              </Row>
              <Row label={t("devices.status.lastApplied")}>
                {peer.last_config_applied_at
                  ? formatAgo(
                      Math.max(0, Math.round((now - Date.parse(peer.last_config_applied_at)) / 1000)),
                      t,
                    )
                  : t("devices.detail.never")}
              </Row>
            </dl>
          </div>

          <p className="text-xs text-muted-fg">{t("devices.status.note")}</p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
