import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Globe, Laptop, Plus, Router, Server, Shield, ShieldOff, Smartphone, X, type LucideIcon } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { networksApi } from "@/api/networks";
import { cn } from "@/lib/utils";
import type { Network } from "@/types/network";

export type NetworkDetailTab = "summary" | "gateway" | "devices";
export type NetworkDetailAction = "addPeer";

interface Props {
  network: Network;
  peers: Array<{ id: number; name: string; peer_type: string; device_type: string | null; assigned_ip: string; is_system?: boolean }>;
  tab: NetworkDetailTab;
  onTabChange: (t: NetworkDetailTab) => void;
  /** The add-device dialog lives on the page, like in Equipos. */
  onAction: (network: Network, action: NetworkDetailAction) => void;
  embedded?: boolean;
}

const PEER_ICONS: Record<string, LucideIcon> = {
  laptop: Laptop,
  ios: Smartphone,
  android: Smartphone,
  router: Router,
  server: Server,
};

function peerIcon(peer: { device_type: string | null; peer_type: string }) {
  const Icon = PEER_ICONS[peer.device_type ?? ""] ?? (peer.peer_type === "branch_office" ? Router : Laptop);
  return <Icon className="size-4" aria-hidden />;
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="rounded-m3-md border border-outline-variant bg-surface p-3.5">
      <h3 className="text-sm font-bold text-on-surface">{title}</h3>
      {hint && <p className="mt-0.5 mb-3 text-xs text-muted-fg">{hint}</p>}
      <div className={cn(hint ? "" : "mt-2.5")}>{children}</div>
    </div>
  );
}

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-m3-md bg-surface p-3">
      <dt className="text-[11px] font-bold text-muted-fg">{label}</dt>
      <dd className={cn("mt-1 truncate text-[13px] font-semibold text-on-surface", mono && "font-mono")}>{value}</dd>
    </div>
  );
}

export function NetworkDetail({ network, peers, tab, onTabChange, onAction, embedded }: Props) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [gatewayIp, setGatewayIp] = useState(network.gateway_ip ?? "");

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["networks"] });
    qc.invalidateQueries({ queryKey: ["routes"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
  };

  const toggleNat = useMutation({
    mutationFn: (enabled: boolean) => networksApi.update(network.id, { nat_enabled: enabled }),
    onSuccess: refresh,
  });

  const toggleRemediation = useMutation({
    mutationFn: (remediation: boolean) => networksApi.update(network.id, { remediation }),
    onSuccess: refresh,
  });

  const setGateway = useMutation({
    mutationFn: (peerId: number | null) => networksApi.update(network.id, { peer_id: peerId, gateway_ip: null }),
    onSuccess: refresh,
  });

  const setBackup = useMutation({
    mutationFn: (peerId: number | null) => networksApi.update(network.id, { backup_peer_id: peerId }),
    onSuccess: refresh,
  });

  const setNextHop = useMutation({
    mutationFn: () => networksApi.update(network.id, { peer_id: null, gateway_ip: gatewayIp || null }),
    onSuccess: refresh,
  });

  const removePeer = useMutation({
    mutationFn: (peerId: number) => networksApi.removePeer(network.id, peerId),
    onSuccess: refresh,
  });

  const gatewayPeers = peers.filter((p) => p.peer_type === "branch_office" || p.is_system);
  // Route failover: while on the backup, peer_id is the backup and the primary is failover_from.
  const primaryId = network.failover_from_peer_id ?? network.peer_id;
  const primary = peers.find((p) => p.id === primaryId);
  const backupCandidates = peers.filter((p) => p.peer_type === "branch_office" && p.id !== primaryId);
  const nameOf = (id: number | null | undefined) => peers.find((p) => p.id === id)?.name ?? "?";
  const isLan = network.network_type === "lan";

  return (
    <section
      aria-label={t("sites.detail.ariaLabel", { name: network.name })}
      className={cn("flex flex-col gap-4", !embedded && "rounded-m3-xl border border-outline-variant bg-surface-1 p-5")}
    >
      {/* ── Hero ─────────────────────────────────────────────────────────── */}
      <div className="flex items-start gap-3">
        <span
          className={cn(
            "flex size-12 shrink-0 items-center justify-center rounded-m3-lg",
            isLan ? "bg-primary/15 text-primary" : "bg-success/15 text-success",
          )}
        >
          {isLan ? <Globe className="size-6" aria-hidden /> : <Router className="size-6" aria-hidden />}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[22px] font-extrabold text-on-surface">{network.name}</h2>
            <Badge variant={isLan ? "default" : "secondary"} className="text-[11px]">{isLan ? "LAN" : "VPN"}</Badge>
            <span
              className={cn(
                "inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold",
                network.nat_enabled ? "bg-success/15 text-success" : "bg-warning/15 text-warning",
              )}
            >
              {network.nat_enabled ? <Shield className="size-3" aria-hidden /> : <ShieldOff className="size-3" aria-hidden />}
              {network.nat_enabled ? "NAT" : t("sites.detail.noNat")}
            </span>
          </div>
          <p className="mt-1 truncate font-mono text-[13px] text-on-surface-variant">
            {network.subnet}{network.description ? ` · ${network.description}` : ""}
          </p>
        </div>
      </div>

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      {network.failover_from_peer_id != null && (
        <p role="status" className="rounded-m3-md border border-warning/40 bg-warning/10 px-3 py-2 text-sm text-on-surface">
          {t("sites.detail.onBackup", {
            backup: nameOf(network.peer_id),
            primary: nameOf(network.failover_from_peer_id),
            time: network.failover_at ? new Date(network.failover_at + (network.failover_at.endsWith("Z") ? "" : "Z"))
              .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "?",
          })}
        </p>
      )}

      <Tabs value={tab} onValueChange={(v) => onTabChange(v as NetworkDetailTab)}>
        <TabsList className="w-full justify-start">
          <TabsTrigger value="summary">{t("sites.detail.tabs.summary")}</TabsTrigger>
          <TabsTrigger value="gateway">{t("sites.detail.tabs.gateway")}</TabsTrigger>
          <TabsTrigger value="devices">{t("sites.detail.tabs.devices")}</TabsTrigger>
        </TabsList>

        {/* Resumen */}
        <TabsContent value="summary" className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Meta label={t("sites.detail.subnet")} value={network.subnet} mono />
            <Meta label={t("sites.detail.type")} value={isLan ? "LAN" : "VPN"} />
            <Meta label={t("sites.detail.devicesWithAccess")} value={String(network.peer_count)} />
          </div>

          <Section title="NAT" hint={t("sites.detail.natHint")}>
            <label className="flex cursor-pointer items-center gap-3">
              <Switch
                checked={network.nat_enabled}
                disabled={toggleNat.isPending}
                onCheckedChange={(v) => toggleNat.mutate(v)}
                aria-label={t("sites.detail.natAria", { name: network.name })}
              />
              <span className="text-sm font-semibold text-on-surface">
                {network.nat_enabled ? t("sites.detail.natEnabled") : t("sites.detail.natDisabled")}
              </span>
            </label>
          </Section>

          <Section title={t("sites.detail.remediationTitle")} hint={t("sites.detail.remediationHint")}>
            <label className="flex cursor-pointer items-center gap-3">
              <Switch
                checked={!!network.remediation}
                disabled={toggleRemediation.isPending}
                onCheckedChange={(v) => toggleRemediation.mutate(v)}
                aria-label={t("sites.detail.remediationAria", { name: network.name })}
              />
              <span className="text-sm font-semibold text-on-surface">
                {network.remediation ? t("sites.detail.remediationOn") : t("sites.detail.remediationOff")}
              </span>
            </label>
          </Section>

          <Section title={t("sites.detail.routes")} hint={t("sites.detail.routesHint")}>
            <Link
              to="/routes"
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-4 text-sm font-semibold text-on-surface hover:bg-surface-2"
            >
              {t("sites.detail.viewServerRoutes")}
              <ArrowRight className="size-4" aria-hidden />
            </Link>
          </Section>
        </TabsContent>

        {/* Gateway */}
        <TabsContent value="gateway" className="space-y-3">
          <Section
            title={t("sites.detail.gatewayDevice")}
            hint={t("sites.detail.gatewayDeviceHint")}
          >
            <Select
              value={primaryId?.toString() ?? "__none__"}
              onValueChange={(v) => setGateway.mutate(v === "__none__" ? null : parseInt(v))}
            >
              <SelectTrigger>
                <SelectValue placeholder={t("sites.detail.noGateway")} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">{t("sites.detail.noGatewayGlobal")}</SelectItem>
                {gatewayPeers.map((p) => (
                  <SelectItem key={p.id} value={p.id.toString()}>
                    <div className="flex items-center gap-2">
                      {peerIcon(p)}
                      <span>{p.name}</span>
                      <span className="font-mono text-xs text-on-surface-variant">{p.assigned_ip}</span>
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {setGateway.isError && <p className="mt-2 text-xs text-danger">{t("sites.detail.gatewaySaveError")}</p>}
          </Section>

          {primary?.peer_type === "branch_office" && (
            <Section title={t("sites.detail.backupTitle")} hint={t("sites.detail.backupHint")}>
              <select
                aria-label={t("sites.detail.backupAria", { name: network.name })}
                className="h-10 w-full rounded-m3-sm border border-outline-variant bg-surface px-3 text-sm text-on-surface"
                value={network.backup_peer_id?.toString() ?? ""}
                disabled={setBackup.isPending}
                onChange={(e) => setBackup.mutate(e.target.value ? parseInt(e.target.value) : null)}
              >
                <option value="">{t("sites.detail.noBackup")}</option>
                {backupCandidates.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
              {setBackup.isError && <p className="mt-2 text-xs text-danger">{t("sites.detail.backupSaveError")}</p>}
            </Section>
          )}

          <Section title={t("sites.detail.nextHopTitle")} hint={t("sites.detail.nextHopHint")}>
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                setNextHop.mutate();
              }}
            >
              <div className="space-y-1">
                <Label htmlFor={`gateway-${network.id}`} className="text-xs">{t("sites.detail.nextHopLabel")}</Label>
                <Input
                  id={`gateway-${network.id}`}
                  className="w-44 font-mono"
                  placeholder="192.168.70.1"
                  value={gatewayIp}
                  onChange={(e) => setGatewayIp(e.target.value)}
                />
              </div>
              <Button type="submit" size="sm" variant="outline" disabled={setNextHop.isPending}>
                {setNextHop.isPending ? t("sites.detail.saving") : t("sites.detail.save")}
              </Button>
            </form>
            {setNextHop.isError && <p className="mt-2 text-xs text-danger">{t("sites.detail.nextHopSaveError")}</p>}
          </Section>
        </TabsContent>

        {/* Equipos */}
        <TabsContent value="devices" className="space-y-3">
          <Section title={t("sites.detail.devicesWithAccess")} hint={t("sites.detail.devicesHint")}>
            {network.peers.length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">{t("sites.detail.noDevices")}</p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {network.peers.map((peer) => (
                  <li key={peer.id} className="flex items-center gap-2.5 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    {peerIcon(peer)}
                    <strong className="font-semibold text-on-surface">{peer.name}</strong>
                    {peer.peer_type === "server" ? (
                      <Badge variant="secondary" className="text-[10px]">{t("sites.detail.server")}</Badge>
                    ) : (
                      <Badge variant="outline" className="text-[10px]">{peer.peer_type}</Badge>
                    )}
                    <code className="font-mono text-xs text-on-surface-variant">{peer.assigned_ip}</code>
                    <button
                      type="button"
                      aria-label={t("sites.detail.remove", { name: peer.name })}
                      onClick={() => removePeer.mutate(peer.id)}
                      disabled={removePeer.isPending}
                      className="ml-auto rounded-full p-1 text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
                    >
                      <X className="size-3.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <Button variant="outline" size="sm" onClick={() => onAction(network, "addPeer")} className="rounded-full">
              <Plus className="mr-1.5 size-4" aria-hidden />
              {t("sites.detail.addDevice")}
            </Button>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}
