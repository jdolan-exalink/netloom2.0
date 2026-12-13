import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Globe, Laptop, Plus, Router, Server, Shield, ShieldOff, Smartphone, X, type LucideIcon } from "lucide-react";
import { Link } from "react-router-dom";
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

  const setGateway = useMutation({
    mutationFn: (peerId: number | null) => networksApi.update(network.id, { peer_id: peerId, gateway_ip: null }),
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
  const isLan = network.network_type === "lan";

  return (
    <section
      aria-label={`Detalle de ${network.name}`}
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
              {network.nat_enabled ? "NAT" : "Sin NAT"}
            </span>
          </div>
          <p className="mt-1 truncate font-mono text-[13px] text-on-surface-variant">
            {network.subnet}{network.description ? ` · ${network.description}` : ""}
          </p>
        </div>
      </div>

      {/* ── Tabs ─────────────────────────────────────────────────────────── */}
      <Tabs value={tab} onValueChange={(v) => onTabChange(v as NetworkDetailTab)}>
        <TabsList className="w-full justify-start">
          <TabsTrigger value="summary">Resumen</TabsTrigger>
          <TabsTrigger value="gateway">Gateway</TabsTrigger>
          <TabsTrigger value="devices">Equipos</TabsTrigger>
        </TabsList>

        {/* Resumen */}
        <TabsContent value="summary" className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Meta label="Subred" value={network.subnet} mono />
            <Meta label="Tipo" value={isLan ? "LAN" : "VPN"} />
            <Meta label="Equipos con acceso" value={String(network.peer_count)} />
          </div>

          <Section title="NAT" hint="Desactivalo si los equipos VPN deben llegar con su IP real (ej: telefonía IP o rutas estáticas en ambos lados).">
            <label className="flex cursor-pointer items-center gap-3">
              <Switch
                checked={network.nat_enabled}
                disabled={toggleNat.isPending}
                onCheckedChange={(v) => toggleNat.mutate(v)}
                aria-label={`NAT de ${network.name}`}
              />
              <span className="text-sm font-semibold text-on-surface">
                {network.nat_enabled ? "NAT habilitado" : "NAT deshabilitado"}
              </span>
            </label>
          </Section>

          <Section title="Rutas" hint="Las redes con gateway crean su ruta automáticamente en el servidor.">
            <Link
              to="/routes"
              className="inline-flex min-h-11 items-center gap-2 rounded-full border border-outline-variant px-4 text-sm font-semibold text-on-surface hover:bg-surface-2"
            >
              Ver rutas del servidor
              <ArrowRight className="size-4" aria-hidden />
            </Link>
          </Section>
        </TabsContent>

        {/* Gateway */}
        <TabsContent value="gateway" className="space-y-3">
          <Section
            title="Equipo gateway"
            hint="La red queda asociada a ese equipo y sus rutas se instalan automáticamente."
          >
            <Select
              value={network.peer_id?.toString() ?? "__none__"}
              onValueChange={(v) => setGateway.mutate(v === "__none__" ? null : parseInt(v))}
            >
              <SelectTrigger>
                <SelectValue placeholder="Sin gateway" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">Sin gateway (red global)</SelectItem>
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
            {setGateway.isError && <p className="mt-2 text-xs text-danger">No se pudo guardar el gateway.</p>}
          </Section>

          <Section title="O IP de siguiente salto" hint="Debe ser un router directamente conectado al servidor.">
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                setNextHop.mutate();
              }}
            >
              <div className="space-y-1">
                <Label htmlFor={`gateway-${network.id}`} className="text-xs">IP del siguiente salto</Label>
                <Input
                  id={`gateway-${network.id}`}
                  className="w-44 font-mono"
                  placeholder="192.168.70.1"
                  value={gatewayIp}
                  onChange={(e) => setGatewayIp(e.target.value)}
                />
              </div>
              <Button type="submit" size="sm" variant="outline" disabled={setNextHop.isPending}>
                {setNextHop.isPending ? "Guardando…" : "Guardar"}
              </Button>
            </form>
            {setNextHop.isError && <p className="mt-2 text-xs text-danger">No se pudo guardar el gateway IP.</p>}
          </Section>
        </TabsContent>

        {/* Equipos */}
        <TabsContent value="devices" className="space-y-3">
          <Section title="Equipos con acceso" hint="Quitar un equipo le quita el acceso a esta red.">
            {network.peers.length === 0 ? (
              <p className="mb-3 text-sm text-on-surface-variant">Ningún equipo tiene acceso asignado.</p>
            ) : (
              <ul className="mb-3 flex flex-col gap-1.5">
                {network.peers.map((peer) => (
                  <li key={peer.id} className="flex items-center gap-2.5 rounded-m3-md bg-surface-2 px-3 py-2.5 text-[13px]">
                    {peerIcon(peer)}
                    <strong className="font-semibold text-on-surface">{peer.name}</strong>
                    {peer.peer_type === "server" ? (
                      <Badge variant="secondary" className="text-[10px]">Servidor</Badge>
                    ) : (
                      <Badge variant="outline" className="text-[10px]">{peer.peer_type}</Badge>
                    )}
                    <code className="font-mono text-xs text-on-surface-variant">{peer.assigned_ip}</code>
                    <button
                      type="button"
                      aria-label={`Quitar ${peer.name}`}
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
              Agregar equipo
            </Button>
          </Section>
        </TabsContent>
      </Tabs>
    </section>
  );
}
