import { Building2, Globe, Plus, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { DeviceIcon } from "@/pages/devices/DeviceIcon";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { Network } from "@/types/network";
import type { Peer } from "@/types/peer";

export type NetworkRowAction = "addPeer" | "delete";

interface Props {
  networks: Network[];
  peers: Peer[];
  selectedId: number | null;
  onSelect: (network: Network) => void;
  onAction: (network: Network, action: NetworkRowAction) => void;
  onToggleNat: (network: Network, enabled: boolean) => void;
  natBusyId: number | null;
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

function GatewayCell({ network, peers }: { network: Network; peers: Peer[] }) {
  const { t } = useTranslation();
  if (network.gateway_ip) {
    return <span className="font-mono text-[13px] text-on-surface">{network.gateway_ip}</span>;
  }
  if (!network.peer_id) return <span className="text-xs text-muted-fg/70">{t("sites.table.noGateway")}</span>;
  const peer = peers.find((p) => p.id === network.peer_id);
  if (!peer) return <span className="text-xs text-muted-fg/70">{t("sites.table.unknown")}</span>;
  return (
    <span className="flex items-center gap-2">
      <DeviceIcon peer={peer as never} className="size-4 text-on-surface-variant" />
      <span className="text-[13px] font-semibold text-on-surface">{peer.name}</span>
    </span>
  );
}

export function NetworksTable({ networks, peers, selectedId, onSelect, onAction, onToggleNat, natBusyId }: Props) {
  const { t } = useTranslation();
  const th = "px-3 py-3.5 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg";

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] border-collapse text-sm">
        <thead>
          <tr className="border-b border-outline-variant">
            <th scope="col" className={cn(th, "pl-5")}>{t("sites.table.network")}</th>
            <th scope="col" className={th}>{t("sites.table.type")}</th>
            <th scope="col" className={th}>{t("sites.table.gateway")}</th>
            <th scope="col" className={th}>{t("sites.table.devices")}</th>
            <th scope="col" className={th}>NAT</th>
            <th scope="col" className={cn(th, "pr-5 text-right")}>{t("sites.table.actions")}</th>
          </tr>
        </thead>
        <tbody>
          {networks.map((network) => {
            const active = network.id === selectedId;
            return (
              <tr
                key={network.id}
                className={cn(
                  "group border-t border-surface-2 transition-colors",
                  active ? "bg-surface-2 shadow-[inset_3px_0_0_var(--md-primary)]" : "hover:bg-surface-2/60",
                )}
              >
                <td className="py-2.5 pr-3 pl-5">
                  <button
                    type="button"
                    onClick={() => onSelect(network)}
                    aria-pressed={active}
                    aria-label={t("sites.table.open", { name: network.name })}
                    className="flex min-h-11 items-center gap-3 rounded-m3-sm text-left focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none"
                  >
                    <span
                      className={cn(
                        "flex size-10 shrink-0 items-center justify-center rounded-m3-md",
                        network.network_type === "lan" ? "bg-primary/15 text-primary" : "bg-success/15 text-success",
                      )}
                    >
                      {network.network_type === "lan" ? (
                        <Building2 className="size-5" aria-hidden />
                      ) : (
                        <Globe className="size-5" aria-hidden />
                      )}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate font-bold text-on-surface">{network.name}</span>
                      <span className="block truncate font-mono text-xs text-muted-fg">{network.subnet}</span>
                    </span>
                  </button>
                </td>

                <td className="px-3">
                  <Badge variant={network.network_type === "lan" ? "default" : "secondary"} className="text-[11px]">
                    {network.network_type === "lan" ? "LAN" : "VPN"}
                  </Badge>
                </td>

                <td className="px-3">
                  <GatewayCell network={network} peers={peers} />
                  {network.failover_from_peer_id != null && (
                    <span className="mt-1 inline-flex rounded-full bg-warning/15 px-2 py-0.5 text-[10px] font-bold text-warning">
                      {t("sites.table.onBackup")}
                    </span>
                  )}
                </td>

                <td className="px-3">
                  {network.peer_count > 0 ? (
                    <span className="inline-flex rounded-full bg-secondary-container px-2.5 py-1 text-xs font-bold text-on-secondary-container">
                      {t("sites.table.deviceCount", { count: network.peer_count })}
                    </span>
                  ) : (
                    <span className="text-xs text-muted-fg/70">—</span>
                  )}
                </td>

                <td className="px-3">
                  <label className="flex min-h-11 cursor-pointer items-center gap-2">
                    <Switch
                      checked={network.nat_enabled}
                      disabled={natBusyId === network.id}
                      onCheckedChange={(v) => onToggleNat(network, v)}
                      aria-label={t("sites.table.natAria", { name: network.name })}
                    />
                    <span className={cn("text-xs font-semibold", network.nat_enabled ? "text-success" : "text-warning")}>
                      {network.nat_enabled ? "NAT" : t("sites.table.noNat")}
                    </span>
                  </label>
                </td>

                <td className="py-2.5 pr-5 pl-3">
                  <div className="flex items-center justify-end gap-0.5">
                    <IconButton label={t("sites.table.addDevice", { name: network.name })} onClick={() => onAction(network, "addPeer")}>
                      <Plus className="size-4" aria-hidden />
                    </IconButton>
                    <IconButton
                      label={t("sites.table.delete", { name: network.name })}
                      onClick={() => onAction(network, "delete")}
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
