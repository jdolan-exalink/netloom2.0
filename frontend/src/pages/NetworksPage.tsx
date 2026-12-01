import { isAxiosError } from "axios";
import { Link } from "react-router-dom";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { networksApi, peersApi } from "@/api/networks";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Plus, Trash2, Globe, Building2, ChevronDown, ChevronRight, Router, Server, Laptop, Smartphone, User, X, ArrowRight, Info, CheckCircle2, ShieldOff, Shield } from "lucide-react";
import { Switch } from "@/components/ui/switch";
import type { Network } from "@/types/network";
import type { Peer } from "@/types/peer";

const schema = z.object({
  name: z.string().min(1, "Required"),
  subnet: z.string().regex(/^\d+\.\d+\.\d+\.\d+\/\d+$/, "Invalid CIDR"),
  description: z.string().optional(),
  network_type: z.enum(["lan", "vpn"]).default("lan"),
  is_default: z.boolean().default(false),
  nat_enabled: z.boolean().default(true),
  peer_id: z.number().nullable().optional(),
  gateway_ip: z.string().optional(),
});
type FormData = z.infer<typeof schema>;

function errorText(error: unknown) {
  if (!error) return "";
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    return typeof detail === "string" ? detail : error.message;
  }
  return String(error);
}

const peerTypeIcons: Record<string, React.ReactNode> = {
  roadwarrior: <Laptop className="h-3 w-3" />,
  branch_office: <Router className="h-3 w-3" />,
  laptop: <Laptop className="h-3 w-3" />,
  ios: <Smartphone className="h-3 w-3" />,
  android: <Smartphone className="h-3 w-3" />,
  router: <Router className="h-3 w-3" />,
  server: <Server className="h-3 w-3" />,
  user: <User className="h-3 w-3" />,
};

function GatewayBadge({ peerId, allPeers }: { peerId: number | null; allPeers: Peer[] }) {
  if (!peerId) return <span className="text-xs text-on-surface-variant/50">Sin gateway</span>;
  const peer = allPeers.find((p) => p.id === peerId);
  if (!peer) return <span className="text-xs text-on-surface-variant/50">Desconocido</span>;
  return (
    <div className="flex items-center gap-2">
      <span className="text-on-surface-variant">{peerTypeIcons[peer.device_type ?? peer.peer_type]}</span>
      <span className="text-xs font-medium">{peer.name}</span>
      <span className="text-[10px] font-mono text-on-surface-variant">{peer.assigned_ip}</span>
    </div>
  );
}

function AddPeerToNetwork({ networkId, allPeers, assignedPeerIds }: { networkId: number; allPeers: Peer[]; assignedPeerIds: number[] }) {
  const [open, setOpen] = useState(false);
  const [selectedPeerId, setSelectedPeerId] = useState<number | null>(null);
  const qc = useQueryClient();

  const addPeer = useMutation({
    mutationFn: ({ networkId, peerId }: { networkId: number; peerId: number }) =>
      networksApi.addPeer(networkId, peerId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setOpen(false);
      setSelectedPeerId(null);
    },
  });

  const available = allPeers.filter((p) => !assignedPeerIds.includes(p.id));

  if (available.length === 0) return null;

  return (
    <>
      <Button variant="ghost" size="icon" onClick={() => setOpen(true)} title="Agregar equipo a esta red">
        <Plus className="h-4 w-4" />
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Agregar equipo a la red</DialogTitle>
            <DialogDescription>Seleccioná el peer que querés agregar.</DialogDescription>
          </DialogHeader>
          <div className="py-4 space-y-2">
            <Select
              value={selectedPeerId?.toString() ?? ""}
              onValueChange={(v) => setSelectedPeerId(parseInt(v))}
            >
              <SelectTrigger>
                <SelectValue placeholder="Elegir equipo…" />
              </SelectTrigger>
              <SelectContent>
                {available.map((p) => (
                  <SelectItem key={p.id} value={p.id.toString()}>
                    <div className="flex items-center gap-2">
                      {peerTypeIcons[p.device_type ?? p.peer_type]}
                      <span>{p.name}</span>
                      {p.is_system && (
                        <Badge variant="secondary" className="text-[10px]">Servidor</Badge>
                      )}
                      {!p.is_system && (
                        <Badge variant="outline" className="text-[10px]">{p.peer_type}</Badge>
                      )}
                      <span className="text-xs font-mono text-on-surface-variant">{p.assigned_ip}</span>
                    </div>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setOpen(false); setSelectedPeerId(null); }}>
              Cancel
            </Button>
            <Button
              onClick={() => selectedPeerId && addPeer.mutate({ networkId, peerId: selectedPeerId })}
              disabled={!selectedPeerId || addPeer.isPending}
            >
              {addPeer.isPending ? "Agregando..." : "Agregar"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function NetworkRow({ network, allPeers }: { network: Network; allPeers: Peer[] }) {
  const [expanded, setExpanded] = useState(false);
  const [gatewayIp, setGatewayIp] = useState(network.gateway_ip ?? "");
  const qc = useQueryClient();

  const del = useMutation({
    mutationFn: (id: number) => networksApi.delete(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["networks"] }),
  });

  const toggleNat = useMutation({
    mutationFn: ({ id, nat_enabled }: { id: number; nat_enabled: boolean }) =>
      networksApi.update(id, { nat_enabled }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["networks"] }),
  });

  const setGateway = useMutation({
    mutationFn: ({ id, peer_id }: { id: number; peer_id: number | null }) =>
      networksApi.update(id, { peer_id, gateway_ip: null }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["networks"] }),
  });

  const setNextHop = useMutation({
    mutationFn: () => networksApi.update(network.id, { peer_id: null, gateway_ip: gatewayIp || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["networks"] }); qc.invalidateQueries({ queryKey: ["routes"] }); },
  });

  const removePeer = useMutation({
    mutationFn: ({ networkId, peerId }: { networkId: number; peerId: number }) =>
      networksApi.removePeer(networkId, peerId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["networks"] }),
  });

  const assignedPeerIds = network.peers.map((p: any) => p.id);

  return (
    <>
      <tr className="border-b last:border-0 hover:bg-surface-2/20">
        <td className="px-4 py-3">
          <button
            onClick={() => setExpanded(!expanded)}
            className="flex items-center gap-2 font-medium"
          >
            {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
            {network.name}
          </button>
        </td>
        <td className="px-4 py-3 font-mono text-xs">{network.subnet}</td>
        <td className="px-4 py-3">
          <Badge variant={network.network_type === "lan" ? "default" : "secondary"}>
            {network.network_type === "lan" ? (
              <span className="flex items-center gap-1"><Building2 className="h-3 w-3" />LAN</span>
            ) : (
              <span className="flex items-center gap-1"><Globe className="h-3 w-3" />VPN</span>
            )}
          </Badge>
        </td>
        <td className="px-4 py-3">
          <div className="flex items-center gap-2">
            <Switch
              checked={network.nat_enabled}
              onCheckedChange={(checked) => toggleNat.mutate({ id: network.id, nat_enabled: checked })}
              disabled={toggleNat.isPending}
            />
            <span className="text-xs text-on-surface-variant">
              {network.nat_enabled
                ? <span className="flex items-center gap-1 text-green-600"><Shield className="h-3 w-3" />NAT</span>
                : <span className="flex items-center gap-1 text-amber-600"><ShieldOff className="h-3 w-3" />Sin NAT</span>
              }
            </span>
          </div>
        </td>
        <td className="px-4 py-3">
          {network.gateway_ip ? <span className="font-mono text-xs">{network.gateway_ip}</span> : <GatewayBadge peerId={network.peer_id} allPeers={allPeers} />}
        </td>
        <td className="px-4 py-3">
          {network.peer_count > 0 ? (
            <Badge variant="outline">{network.peer_count} peer{network.peer_count !== 1 ? "s" : ""}</Badge>
          ) : (
            <span className="text-on-surface-variant/50">—</span>
          )}
        </td>
        <td className="px-4 py-3 text-right">
          <div className="flex items-center justify-end gap-1">
            <AddPeerToNetwork networkId={network.id} allPeers={allPeers} assignedPeerIds={assignedPeerIds} />
            <Button variant="ghost" size="icon" onClick={() => del.mutate(network.id)}>
              <Trash2 className="h-4 w-4 text-danger" />
            </Button>
          </div>
        </td>
      </tr>
      {(del.error || toggleNat.error || setGateway.error || setNextHop.error || removePeer.error) && <tr><td colSpan={7} role="alert" className="px-4 py-2 text-danger text-sm">{errorText(del.error || toggleNat.error || setGateway.error || setNextHop.error || removePeer.error)}</td></tr>}
      {expanded && (
        <tr className="bg-surface-2/10">
          <td colSpan={7} className="px-4 py-3">
            <div className="ml-6 space-y-3">
              <div className="flex items-center gap-2 text-xs">
                <Router className="h-3.5 w-3.5 text-on-surface-variant" />
                <span className="text-on-surface-variant">Gateway:</span>
                <Select
                  value={network.peer_id?.toString() ?? "__none__"}
                  onValueChange={(v) =>
                    setGateway.mutate({ id: network.id, peer_id: v === "__none__" ? null : parseInt(v) })
                  }
                >
                  <SelectTrigger className="h-6 text-xs w-52">
                    <SelectValue placeholder="Sin gateway" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">
                      <span className="text-on-surface-variant">Sin gateway</span>
                    </SelectItem>
                    {allPeers.filter(p => p.peer_type === "branch_office" || p.is_system).map((p) => (
                      <SelectItem key={p.id} value={p.id.toString()}>
                        <div className="flex items-center gap-2">
                          {peerTypeIcons[p.device_type ?? p.peer_type]}
                          <span>{p.name}</span>
                          <span className="font-mono text-xs text-on-surface-variant">{p.assigned_ip}</span>
                        </div>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <ArrowRight className="h-3 w-3 mx-1 text-on-surface-variant" />
                <span className="text-on-surface-variant">Red:</span>
                <span className="font-mono text-primary">{network.subnet}</span>
              </div>
              <form className="flex flex-wrap items-center gap-2" onSubmit={e => { e.preventDefault(); setNextHop.mutate(); }}>
                <Label htmlFor={`gateway-${network.id}`}>O gateway por IP:</Label>
                <Input id={`gateway-${network.id}`} className="w-44 h-8" placeholder="192.168.70.1" value={gatewayIp} onChange={e => setGatewayIp(e.target.value)} />
                <Button size="sm" variant="outline" disabled={setNextHop.isPending}>Guardar gateway IP</Button>
                <span className="text-xs text-on-surface-variant">Debe ser un router directamente conectado al servidor.</span>
              </form>
              <div className="border-t border-on-surface-variant/10 pt-2">
                <p className="text-xs text-on-surface-variant font-medium mb-2">Equipos con acceso:</p>
                {network.peers.length === 0 ? (
                  <p className="text-xs text-on-surface-variant/50">Ningún equipo tiene acceso asignado</p>
                ) : (
                  <div className="space-y-1">
                    {network.peers.map((peer: any) => (
                      <div key={peer.id} className="flex items-center gap-3 text-xs py-1 px-2 rounded hover:bg-surface-2/30">
                        <span className="text-on-surface-variant">
                          {peerTypeIcons[peer.device_type ?? peer.peer_type] ?? <Laptop className="h-3 w-3" />}
                        </span>
                        <span className="font-medium">{peer.name}</span>
                        {peer.is_system ? (
                          <Badge variant="secondary" className="text-[10px]">Servidor</Badge>
                        ) : (
                          <Badge variant="outline" className="text-[10px]">{peer.peer_type}</Badge>
                        )}
                        <span className="font-mono text-on-surface-variant">{peer.assigned_ip}</span>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-5 w-5 ml-auto"
                          onClick={() => removePeer.mutate({ networkId: network.id, peerId: peer.id })}
                        >
                          <X className="h-3 w-3 text-danger" />
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

export function NetworksPage() {
  const qc = useQueryClient();
  const [showForm, setShowForm] = useState(false);

  const { data: networks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });

  const { data: allPeers = [] } = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
  });

  const create = useMutation({
    mutationFn: (data: FormData) => networksApi.create({ ...data, gateway_ip: data.gateway_ip || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["networks"] }); setShowForm(false); },
  });

  const { register, handleSubmit, formState: { errors, isSubmitting }, reset, setValue, watch } = useForm<FormData>({
    resolver: zodResolver(schema),
    defaultValues: { network_type: "lan", nat_enabled: true },
  });

  const onSubmit = async (data: FormData) => {
    try { await create.mutateAsync(data); reset(); } catch { /* Error displayed above the form. */ }
  };

  const bovpnPeers = allPeers.filter((p: Peer) => p.peer_type === "branch_office");
  const lanNetworks = networks.filter((n) => n.network_type === "lan");
  const vpnNetworks = networks.filter((n) => n.network_type === "vpn");

  const applyChanges = useMutation({
    mutationFn: () => networksApi.apply(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      qc.invalidateQueries({ queryKey: ["peers"] });
    },
  });

  return (
    <div className="space-y-6">
      {/* Explanation Card */}
      <Card className="bg-surface border-primary/10">
        <CardContent className="pt-6">
          <div className="flex items-start gap-3">
            <div className="p-2 rounded-lg bg-primary/10 mt-0.5">
              <Info className="h-5 w-5 text-primary" />
            </div>
            <div className="space-y-2">
              <h3 className="font-sans font-bold text-on-surface">Redes y acceso entre equipos</h3>
              <p className="text-sm text-on-surface-variant">
                Acá se gestionan las redes que los sitios exponen al resto de la VPN.
                Cuando creás un Sitio, las subredes remotas se registran automáticamente como redes con ese peer como <strong>gateway</strong>.
              </p>
              <div className="flex items-center gap-2 text-xs text-on-surface-variant">
                <Router className="h-3.5 w-3.5" />
                <span>Gateway del sitio</span>
                <ArrowRight className="h-3 w-3" />
                <span>Expone su red local</span>
                <ArrowRight className="h-3 w-3" />
                <span>Otros equipos acceden según las reglas</span>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      <p className="text-sm text-on-surface-variant"><Link to="/routes" className="text-primary underline">Ver rutas existentes y pendientes</Link></p>
      {applyChanges.error && <p role="alert" className="text-danger">{errorText(applyChanges.error)}</p>}
      {/* BOVPN Peers Summary */}
      {bovpnPeers.length > 0 && (
        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-sm font-medium font-sans text-on-surface">Sitios activos</CardTitle>
                <CardDescription>Sitios y las redes que exponen</CardDescription>
              </div>
              <Button
                size="sm"
                className="bg-green-600 hover:bg-green-700 text-white"
                onClick={() => applyChanges.mutate()}
                disabled={applyChanges.isPending}
              >
                {applyChanges.isPending ? (
                  <span className="flex items-center gap-2">Aplicando...</span>
                ) : (
                  <span className="flex items-center gap-2"><CheckCircle2 className="h-4 w-4" /> Aplicar cambios</span>
                )}
              </Button>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 p-4">
              {bovpnPeers.map((peer: Peer) => (
                <div key={peer.id} className="bg-surface-1 rounded-lg p-4 border border-outline-variant/10">
                  <div className="flex items-center gap-2">
                    <Router className="h-4 w-4 text-primary" />
                    <span className="text-sm font-semibold text-on-surface">{peer.name}</span>
                    <Badge variant="outline" className="text-[10px]">{peer.assigned_ip}</Badge>
                  </div>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {/* LAN Networks Table */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-sm font-medium font-sans text-on-surface">Redes LAN</CardTitle>
              <CardDescription>Subredes expuestas por branch offices</CardDescription>
            </div>
            <Button size="sm" onClick={() => setShowForm(!showForm)}>
              <Plus className="h-4 w-4" /> Agregar red
            </Button>
          </div>
        </CardHeader>

        {showForm && (
          <CardContent className="pb-4">
            <Card className="bg-surface-2/30">
              <CardHeader><CardTitle className="text-sm">Nueva red</CardTitle></CardHeader>
              <CardContent>
                <form onSubmit={handleSubmit(onSubmit)} className="grid grid-cols-2 gap-3">
                  <div className="space-y-1">
                    <Label>Nombre</Label>
                    <Input placeholder="Planta Principal" {...register("name")} />
                    {errors.name && <p className="text-xs text-danger">{errors.name.message}</p>}
                  </div>
                  <div className="space-y-1">
                    <Label>Subnet (CIDR)</Label>
                    <Input placeholder="192.168.1.0/24" {...register("subnet")} />
                    {errors.subnet && <p className="text-xs text-danger">{errors.subnet.message}</p>}
                  </div>
                  <div className="space-y-1">
                    <Label>Tipo</Label>
                    <Select
                      value={watch("network_type")}
                      onValueChange={(v) => setValue("network_type", v as "lan" | "vpn")}
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="lan">
                          <div className="flex items-center gap-2">
                            <Building2 className="h-4 w-4" />
                            LAN
                          </div>
                        </SelectItem>
                        <SelectItem value="vpn">
                          <div className="flex items-center gap-2">
                            <Globe className="h-4 w-4" />
                            VPN
                          </div>
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1">
                    <Label>Descripción</Label>
                    <Input placeholder="Opcional" {...register("description")} />
                  </div>
                  <div className="col-span-2 flex items-center gap-3 py-1">
                    <Switch
                      id="nat_enabled"
                      checked={watch("nat_enabled") ?? true}
                      onCheckedChange={(v) => setValue("nat_enabled", v)}
                    />
                    <div>
                      <Label htmlFor="nat_enabled" className="cursor-pointer">NAT habilitado</Label>
                      <p className="text-xs text-on-surface-variant">Desactivar si los clientes VPN deben llegar con su IP real (ej: telefonía IP, rutas estáticas de ambos lados)</p>
                    </div>
                  </div>
                  <div className="space-y-1">
                    <Label>Gateway de sucursal</Label>
                    <Select value={watch("peer_id")?.toString() ?? "none"} onValueChange={v => { setValue("peer_id", v === "none" ? null : Number(v)); if (v !== "none") setValue("gateway_ip", ""); }}>
                      <SelectTrigger><SelectValue placeholder="Red conectada / gateway IP" /></SelectTrigger>
                      <SelectContent><SelectItem value="none">Red conectada / gateway IP</SelectItem>{allPeers.filter(p => p.peer_type === "branch_office" || p.is_system).map(p => <SelectItem key={p.id} value={String(p.id)}>{p.name}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1"><Label>O IP de siguiente salto</Label><Input placeholder="192.168.70.1" disabled={watch("peer_id") != null} {...register("gateway_ip")} /></div>
                  <p className="col-span-2 text-xs text-on-surface-variant">Al guardar una red con gateway se instala su ruta automáticamente. Si es una red conectada al servidor, se utiliza la ruta de la interfaz. Sin gateway ni conexión directa quedará pendiente.</p>
                  {create.error && <p className="col-span-2 text-sm text-danger" role="alert">{errorText(create.error)}</p>}
                  <div className="col-span-2 flex gap-2">
                    <Button type="submit" size="sm" disabled={isSubmitting}>Guardar</Button>
                    <Button type="button" variant="outline" size="sm" onClick={() => setShowForm(false)}>Cancelar</Button>
                  </div>
                </form>
              </CardContent>
            </Card>
          </CardContent>
        )}

        <CardContent className="p-0">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b bg-surface-2/40">
                <th className="text-left px-4 py-2 font-medium">Red</th>
                <th className="text-left px-4 py-2 font-medium">Subnet</th>
                <th className="text-left px-4 py-2 font-medium">Tipo</th>
                <th className="text-left px-4 py-2 font-medium">NAT</th>
                <th className="text-left px-4 py-2 font-medium">Gateway del sitio</th>
                <th className="text-left px-4 py-2 font-medium">Acceso</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {lanNetworks.length === 0 ? (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-on-surface-variant">
                  <div className="flex flex-col items-center gap-2">
                    <Building2 className="h-6 w-6 text-on-surface-variant/30" />
                    <p>No hay redes LAN registradas</p>
                    <p className="text-xs text-on-surface-variant/50">Creá un Sitio con subredes remotas para agregar redes automáticamente</p>
                  </div>
                </td></tr>
              ) : lanNetworks.map((n) => (
                <NetworkRow key={n.id} network={n} allPeers={allPeers} />
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      {/* VPN Networks Table */}
      {vpnNetworks.length > 0 && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium font-sans text-on-surface">Redes VPN</CardTitle>
            <CardDescription>Subredes de túneles VPN site-to-site</CardDescription>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40">
                  <th className="text-left px-4 py-2 font-medium">Red</th>
                  <th className="text-left px-4 py-2 font-medium">Subnet</th>
                  <th className="text-left px-4 py-2 font-medium">Tipo</th>
                  <th className="text-left px-4 py-2 font-medium">NAT</th>
                  <th className="text-left px-4 py-2 font-medium">Gateway</th>
                  <th className="text-left px-4 py-2 font-medium">Acceso</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody>
                {vpnNetworks.map((n) => (
                  <NetworkRow key={n.id} network={n} allPeers={allPeers} />
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
