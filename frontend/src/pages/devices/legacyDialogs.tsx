// 1.x dialogs and wizards moved verbatim from PeersPage.tsx (fase 2). Restyle later.
import { isAxiosError } from "axios";
import { useAuth } from "@/contexts/AuthContext";
import { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { peersApi } from "@/api/peers";
import { networksApi, groupsApi } from "@/api/networks";
import { useForm, useFieldArray } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { formatHandshake, formatBytes } from "@/lib/utils";
import { Apple, Building2, ChevronLeft, ChevronRight, Download, Laptop, Monitor, Pencil, Plus, QrCode, RotateCcw, Router, Server, Smartphone, Trash2, User, Users } from "lucide-react";
import type { Peer } from "@/types/peer";

type PeerConfigFormat = "standard" | "mikrotik";

export async function downloadPeerConfigFile(peer: Peer, format: PeerConfigFormat): Promise<void> {
  const url = format === "mikrotik"
    ? peersApi.mikrotikConfigUrl(peer.id)
    : peersApi.configUrl(peer.id);
  const filename = format === "mikrotik"
    ? `${peer.name}-mikrotik.txt`
    : `${peer.name}.conf`;

  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }

  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(objectUrl);
}

export function PeerStatusDot({ peer }: { peer: Peer }) {
  if (peer.is_system) {
    return (
      <div className="flex items-center justify-center">
        <span
          className="h-3 w-3 rounded-full bg-green-500 inline-block"
          title="Servidor WireGuard online"
          style={{ animation: "statusPulse 2s ease-in-out infinite" }}
        />
      </div>
    );
  }

  const isOnline = peer.is_online;
  const syncStatus = peer.sync_status;

  if (isOnline && syncStatus === "yellow") {
    return (
      <div className="flex items-center justify-center">
        <span
          className="h-3 w-3 rounded-full inline-block"
          title={peer.sync_message || "Conectado; configuración pendiente de confirmación"}
          style={{ animation: "trafficLight 6s ease-in-out infinite" }}
        />
      </div>
    );
  }

  const color = isOnline ? "bg-green-500" : "bg-red-500";
  const title = isOnline ? "Conectado" : "Desconectado";

  return (
    <div className="flex items-center justify-center">
      <span
        className={`h-3 w-3 rounded-full ${color} inline-block`}
        title={title}
        style={{ animation: "statusPulse 2s ease-in-out infinite" }}
      />
    </div>
  );
}

export function QrCodeDialog({ peer, open, onOpenChange }: { peer: Peer | null; open: boolean; onOpenChange: (open: boolean) => void }) {
  const [qrSrc, setQrSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!peer || !open) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setQrSrc(null);

    fetch(`/api/peers/${peer.id}/qrcode`, { credentials: "include" })
      .then(async (res) => {
        if (!res.ok) {
          const text = await res.text();
          throw new Error(text || `HTTP ${res.status}`);
        }
        return res.blob();
      })
      .then((blob) => {
        if (!cancelled) {
          setQrSrc(URL.createObjectURL(blob));
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err.message);
          setLoading(false);
        }
      });

    return () => { cancelled = true; };
  }, [peer?.id, open]);

  if (!peer) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>QR Code — {peer.name}</DialogTitle>
          <DialogDescription>Escanealo con la app de WireGuard para configurar este equipo.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col items-center gap-4 py-4">
          {loading && <p className="text-sm text-on-surface-variant">Loading QR code...</p>}
          {error && <p className="text-sm text-danger">{error}</p>}
          {qrSrc && <img src={qrSrc} alt="QR code" className="max-w-xs border rounded" />}
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void downloadPeerConfigFile(peer, "standard")}
            >
              <Download className="h-4 w-4 mr-2" /> Standard (.conf)
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void downloadPeerConfigFile(peer, "mikrotik")}
            >
              <Download className="h-4 w-4 mr-2" /> MikroTik (.txt)
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function ConfigSyncDialog({ peer, close }: { peer: Peer; close: () => void }) {
  const qc = useQueryClient();
  const { user } = useAuth();
  const [iface, setIface] = useState("");
  const [error, setError] = useState("");
  const ack = useMutation({ mutationFn: () => peersApi.acknowledgeConfig(peer.id, peer.config_revision), onSuccess: () => { qc.invalidateQueries({ queryKey: ["peers"] }); close(); } });
  const downloadUpdate = async () => {
    try {
      const response = await peersApi.updateMikrotik(peer.id, iface);
      const url = URL.createObjectURL(new Blob([response.data], { type: "text/plain" }));
      const a = document.createElement("a"); a.href = url; a.download = `netloom-${peer.id}-actualizar-rutas.txt`; a.click(); URL.revokeObjectURL(url);
      qc.invalidateQueries({ queryKey: ["peers"] });
    } catch (e) { setError(isAxiosError(e) ? String(e.response?.data?.detail ?? e.message) : String(e)); }
  };
  return <Dialog open onOpenChange={v => { if (!v) close(); }}><DialogContent><DialogHeader><DialogTitle>Aplicar configuración — {peer.name}</DialogTitle><DialogDescription>Revisión {peer.config_revision}. {peer.sync_message}</DialogDescription></DialogHeader>
    <p className="text-sm">Descargá y aplicá la configuración en el equipo. La descarga no confirma su aplicación. Los clientes compatibles pueden confirmar la revisión automáticamente.</p>
    <Button variant="outline" onClick={() => void downloadPeerConfigFile(peer, "standard")}>Descargar configuración actual</Button>
    {peer.peer_type === "branch_office" && <div className="space-y-2"><Label>Interfaz WireGuard existente en MikroTik</Label><Input value={iface} onChange={e => setIface(e.target.value)} placeholder="Ej.: wireguard1" /><Button variant="outline" onClick={() => void downloadUpdate()} disabled={!/^[a-zA-Z0-9_-]{1,32}$/.test(iface)}>Descargar actualización de rutas</Button><p className="text-xs text-on-surface-variant">Actualiza el equipo existente y reemplaza solo las rutas con la marca de NetLoom. Revisá las rutas anteriores creadas a mano.</p></div>}
    {(error || ack.error) && <p role="alert" className="text-danger text-sm">{error || (isAxiosError(ack.error) ? String(ack.error.response?.data?.detail ?? ack.error.message) : String(ack.error))}</p>}
    {user?.is_admin && <Button onClick={() => ack.mutate()} disabled={ack.isPending || peer.config_revision <= 0}>Confirmar que apliqué la revisión {peer.config_revision}</Button>}
  </DialogContent></Dialog>;
}

type WizardType = "roadwarrior" | "branch_office" | null;

// ─── Edit Peer Form ─────────────────────────────────────────────────────────

export function EditPeerForm({ peer, onSuccess, onCancel }: { peer: Peer; onSuccess: () => void; onCancel: () => void }) {
  const { register, handleSubmit, formState: { isSubmitting } } = useForm({
    defaultValues: {
      name: peer.name,
      description: peer.description || "",
      device_type: peer.device_type || "laptop",
    },
  });

  const onSubmit = async (data: { name: string; description: string; device_type: string }) => {
    await peersApi.update(peer.id, {
      name: data.name,
      description: data.description || null,
      device_type: data.device_type as "laptop" | "ios" | "android" | "server" | "router" | "user",
    });
    onSuccess();
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
      <div>
        <Label className="text-xs font-semibold">Name</Label>
        <Input {...register("name")} className="mt-1" />
      </div>
      <div>
        <Label className="text-xs font-semibold">Description</Label>
        <Input {...register("description")} placeholder="Optional description" className="mt-1" />
      </div>
      <div>
        <Label className="text-xs font-semibold">Device Type</Label>
        <select {...register("device_type")} className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm mt-1">
          <option value="laptop">Laptop</option>
          <option value="ios">iOS</option>
          <option value="android">Android</option>
          <option value="server">Servidor</option>
        </select>
      </div>
      <div className="flex justify-end gap-2 pt-2">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel}>Cancelar</Button>
        <Button type="submit" disabled={isSubmitting} size="sm">
          {isSubmitting ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

const rwSchema = z.object({
  name: z.string().min(1, "Required"),
  device_type: z.enum(["laptop", "ios", "android", "server"]),
  tunnel_mode: z.enum(["full", "split"]),
  network_id: z.coerce.number().optional().nullable(),
  dns: z.string().optional(),
  group_ids: z.array(z.coerce.number()),
  persistent_keepalive: z.coerce.number().default(25),
});

const boSchema = z.object({
  name: z.string().min(1, "Required"),
  device_type: z.enum(["router", "server"]),
  network_id: z.coerce.number().optional().nullable(),
  remote_subnets: z.array(z.object({ cidr: z.string().regex(/^\d+\.\d+\.\d+\.\d+\/\d+$/, "Invalid CIDR") })).min(1),
  dns: z.string().optional(),
  group_ids: z.array(z.coerce.number()),
  persistent_keepalive: z.coerce.number().default(25),
});

type RWForm = z.infer<typeof rwSchema>;
type BOForm = z.infer<typeof boSchema>;

const deviceIcons: Record<string, React.ReactNode> = {
  laptop: <Laptop className="h-4 w-4" />,
  ios: <Smartphone className="h-4 w-4" />,
  android: <Smartphone className="h-4 w-4" />,
  router: <Router className="h-4 w-4" />,
  server: <Server className="h-4 w-4" />,
  user: <User className="h-4 w-4" />,
};

const osIcons: Record<string, React.ReactNode> = {
  windows: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M3 5.5l8-1.5v11l-8-1.5V5.5zm8 13l8-1.5v-11l-8 1.5v11zm0-14.5l8 1.5v11l-8-1.5V4zm0 14.5l8-1.5v-11l-8 1.5v11z"/>
    </svg>
  ),
  macos: <Apple className="h-3.5 w-3.5" />,
  linux: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M12 2C6.48 2 2 4.69 2 8c0 1.65.67 3.14 1.76 4.26l-1.76 5.74L9 16v3c0 1.1.9 2 2 2h4c1.1 0 2-.9 2-2v-3l2.82-1.26L20.24 12c1.09-1.12 1.76-2.61 1.76-4.26 0-3.31-4.48-6-10-6zm2 14h-4v-2h4v2zm-4-4V9l-2 1 2 1v5h4l-2-1z"/>
    </svg>
  ),
  android: (
    <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="currentColor">
      <path d="M17.6 9.48l1.84-3.18c.16-.31.04-.69-.26-.85c-.29-.15-.65-.06-.83.26l-1.59 2.76l-2.13-2.13c-.18-.18-.43-.28-.7-.28c-.28 0-.53.11-.71.29L8.52 9.68c-.18.18-.28.43-.28.71c0 .27.11.52.28.7l4.11 4.11c.18.18.43.28.7.28c.27 0 .52-.11.7-.28l3.47-6.08zM5.83 12.5c-.48.48-.77 1.12-.77 1.82c0 .7.29 1.34.77 1.82l2.17 2.17c.48.48 1.12.77 1.82.77c.7 0 1.34-.29 1.82-.77l2.17-2.17c.48-.48.77-1.12.77-1.82c0-.7-.29-1.34-.77-1.82l-2.17-2.17c-.48-.48-1.12-.77-1.82-.77c-.7 0-1.34.29-1.82.77L5.83 12.5z"/>
    </svg>
  ),
  ios: <Smartphone className="h-3.5 w-3.5" />,
};

export function RoadWarriorWizard({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [step, setStep] = useState(0);
  const [createdPeer, setCreatedPeer] = useState<Peer | null>(null);
  const [showQr, setShowQr] = useState(false);

  const { data: networks = [] } = useQuery({ queryKey: ["networks"], queryFn: () => networksApi.list().then((r) => r.data) });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const { register, handleSubmit, watch, setValue, formState: { errors, isSubmitting } } = useForm<RWForm>({
    resolver: zodResolver(rwSchema),
    defaultValues: { device_type: "laptop", tunnel_mode: "split", group_ids: [], persistent_keepalive: 25 },
  });

  const selectedGroups = watch("group_ids") as number[];

  const onSubmit = async (data: RWForm) => {
    const res = await peersApi.createRoadWarrior(data);
    setCreatedPeer(res.data);
    setStep(3);
  };

  const steps = ["Info", "Network", "Groups", "Done"];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">New RoadWarrior</CardTitle>
        <CardDescription>
          <StepIndicator steps={steps} current={step} />
        </CardDescription>
      </CardHeader>
      <CardContent>
        {step < 3 ? (
          <form onSubmit={handleSubmit(onSubmit)}>
            {step === 0 && (
              <div className="space-y-3">
                <div className="space-y-1">
                  <Label>Name / Device</Label>
                  <Input placeholder="Juan iPhone" {...register("name")} />
                  {errors.name && <p className="text-xs text-danger">{errors.name.message}</p>}
                </div>
                <div className="space-y-1">
                  <Label>Device Type</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("device_type")}>
                    <option value="laptop">Laptop / Desktop</option>
                    <option value="ios">iOS</option>
                    <option value="android">Android</option>
                    <option value="server">Servidor</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <Label>Tunnel Mode</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("tunnel_mode")}>
                    <option value="split">Split Tunnel (route only allowed zones)</option>
                    <option value="full">Full Tunnel (all traffic through VPN)</option>
                  </select>
                </div>
              </div>
            )}
            {step === 1 && (
              <div className="space-y-3">
                <div className="space-y-1">
                  <Label>LAN Network (optional)</Label>
                  <p className="text-xs text-on-surface-variant">Asociala a una red si este equipo pertenece a un sitio</p>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("network_id")}>
                    <option value="">None — VPN IP only</option>
                    {networks.filter(n => n.network_type === "lan").map((n) => <option key={n.id} value={n.id}>{n.name} ({n.subnet})</option>)}
                  </select>
                  {errors.network_id && <p className="text-xs text-danger">{errors.network_id.message}</p>}
                </div>
                <div className="space-y-1">
                  <Label>DNS (optional)</Label>
                  <Input placeholder="10.10.10.10" {...register("dns")} />
                </div>
              </div>
            )}
            {step === 2 && (
              <div className="space-y-3">
                <p className="text-sm text-on-surface-variant">Assign to groups to inherit access policies</p>
                {/* Hidden input to register group_ids with react-hook-form */}
                <input type="hidden" {...register("group_ids")} />
                <div className="space-y-2">
                  {groups.length === 0 ? (
                    <p className="text-sm text-on-surface-variant">Sin grupos todavía: el equipo no va a llegar a ninguna red</p>
                  ) : groups.map((g) => {
                    const checked = selectedGroups.includes(g.id);
                    return (
                      <label key={g.id} className="flex items-center gap-2 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => {
                            const next = checked
                              ? selectedGroups.filter((id) => id !== g.id)
                              : [...selectedGroups, g.id];
                            setValue("group_ids", next);
                          }}
                        />
                        <span className="text-sm font-mono">{g.name}</span>
                        {g.description && <span className="text-xs text-on-surface-variant">— {g.description}</span>}
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="flex justify-between mt-4">
              <div>
                {step > 0 && <Button type="button" variant="outline" size="sm" onClick={() => setStep(step - 1)}><ChevronLeft className="h-4 w-4" /> Back</Button>}
              </div>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={onCancel}>Cancelar</Button>
                {step < 2
                  ? <Button type="button" size="sm" onClick={() => setStep(step + 1)}>Next <ChevronRight className="h-4 w-4" /></Button>
                  : <Button type="submit" size="sm" disabled={isSubmitting}>{isSubmitting ? "Creating..." : "Create Peer"}</Button>
                }
              </div>
            </div>
          </form>
        ) : (
          createdPeer && (
            <div className="space-y-4">
              <div className="rounded-md bg-green-50 border border-green-200 px-4 py-3 text-sm text-green-800">
                Peer <strong>{createdPeer.name}</strong> created — IP: <code>{createdPeer.assigned_ip}</code>
              </div>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "standard")}
                >
                  <Download className="h-4 w-4" /> Standard .conf
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "mikrotik")}
                >
                  <Router className="h-4 w-4" /> MikroTik (.txt)
                </Button>
                <Button size="sm" variant="outline" onClick={() => setShowQr(true)}>
                  <QrCode className="h-4 w-4" /> View QR
                </Button>
                <Button size="sm" onClick={onDone}>Done</Button>
              </div>
            </div>
          )
        )}
      </CardContent>
      <QrCodeDialog peer={createdPeer} open={showQr} onOpenChange={setShowQr} />
    </Card>
  );
}

// ─── Sitio Wizard ───────────────────────────────────────────────────

export function BranchOfficeWizard({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [step, setStep] = useState(0);
  const [createdPeer, setCreatedPeer] = useState<Peer | null>(null);

  const { data: networks = [] } = useQuery({ queryKey: ["networks"], queryFn: () => networksApi.list().then((r) => r.data) });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const { register, handleSubmit, control, watch, setValue, formState: { errors, isSubmitting } } = useForm<BOForm>({
    resolver: zodResolver(boSchema),
    defaultValues: { device_type: "router", remote_subnets: [{ cidr: "" }], group_ids: [], persistent_keepalive: 25 },
  });

  const { fields, append, remove } = useFieldArray({ control, name: "remote_subnets" });
  const selectedGroups = watch("group_ids") as number[];

  const onSubmit = async (data: BOForm) => {
    const res = await peersApi.createBranchOffice({
      ...data,
      remote_subnets: data.remote_subnets.map((s) => s.cidr),
    });
    setCreatedPeer(res.data);
    setStep(3);
  };

  const steps = ["Info", "Subnets", "Groups", "Done"];

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">New Sitio</CardTitle>
        <CardDescription><StepIndicator steps={steps} current={step} /></CardDescription>
      </CardHeader>
      <CardContent>
        {step < 3 ? (
          <form onSubmit={handleSubmit(onSubmit)}>
            {step === 0 && (
              <div className="space-y-3">
                <div className="space-y-1">
                  <Label>Site Name</Label>
                  <Input placeholder="Sucursal Rosario" {...register("name")} />
                  {errors.name && <p className="text-xs text-danger">{errors.name.message}</p>}
                </div>
                <div className="space-y-1">
                  <Label>Router Type</Label>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("device_type")}>
                    <option value="router">Router (MikroTik, OPNsense, OpenWrt, Linux)</option>
                    <option value="server">Servidor</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <Label>LAN Network (optional)</Label>
                  <p className="text-xs text-on-surface-variant">Asociala a una red si este equipo pertenece a un sitio</p>
                  <select className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...register("network_id")}>
                    <option value="">None — VPN IP only</option>
                    {networks.filter(n => n.network_type === "lan").map((n) => <option key={n.id} value={n.id}>{n.name} ({n.subnet})</option>)}
                  </select>
                  {errors.network_id && <p className="text-xs text-danger">{errors.network_id.message}</p>}
                </div>
              </div>
            )}
            {step === 1 && (
              <div className="space-y-3">
                <p className="text-sm text-on-surface-variant">LAN subnets behind this router that the VPN should route</p>
                {fields.map((f, i) => (
                  <div key={f.id} className="flex gap-2">
                    <Input placeholder="192.168.50.0/24" {...register(`remote_subnets.${i}.cidr`)} />
                    {fields.length > 1 && (
                      <Button type="button" variant="ghost" size="icon" onClick={() => remove(i)}>
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    )}
                  </div>
                ))}
                <Button type="button" variant="outline" size="sm" onClick={() => append({ cidr: "" })}>
                  <Plus className="h-4 w-4" /> Add Subnet
                </Button>
                <div className="space-y-1">
                  <Label>DNS (optional)</Label>
                  <Input placeholder="10.10.10.10" {...register("dns")} />
                </div>
              </div>
            )}
            {step === 2 && (
              <div className="space-y-3">
                <p className="text-sm text-on-surface-variant">Assign to groups to define which central zones this branch can reach</p>
                {/* Hidden input to register group_ids with react-hook-form */}
                <input type="hidden" {...register("group_ids")} />
                <div className="space-y-2">
                  {groups.length === 0 ? (
                    <p className="text-sm text-on-surface-variant">No groups yet</p>
                  ) : groups.map((g) => {
                    const checked = selectedGroups.includes(g.id);
                    return (
                      <label key={g.id} className="flex items-center gap-2 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => {
                            const next = checked ? selectedGroups.filter((id) => id !== g.id) : [...selectedGroups, g.id];
                            setValue("group_ids", next);
                          }}
                        />
                        <span className="text-sm font-mono">{g.name}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="flex justify-between mt-4">
              <div>
                {step > 0 && <Button type="button" variant="outline" size="sm" onClick={() => setStep(step - 1)}><ChevronLeft className="h-4 w-4" /> Back</Button>}
              </div>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={onCancel}>Cancelar</Button>
                {step < 2
                  ? <Button type="button" size="sm" onClick={() => setStep(step + 1)}>Next <ChevronRight className="h-4 w-4" /></Button>
                  : <Button type="submit" size="sm" disabled={isSubmitting}>{isSubmitting ? "Creating..." : "Create Peer"}</Button>
                }
              </div>
            </div>
          </form>
        ) : (
          createdPeer && (
            <div className="space-y-4">
              <div className="rounded-md bg-green-50 border border-green-200 px-4 py-3 text-sm text-green-800">
                Branch office <strong>{createdPeer.name}</strong> created — VPN IP: <code>{createdPeer.assigned_ip}</code>
              </div>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "standard")}
                >
                  <Download className="h-4 w-4" /> Standard .conf
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void downloadPeerConfigFile(createdPeer, "mikrotik")}
                >
                  <Router className="h-4 w-4" /> MikroTik (.txt)
                </Button>
                <Button size="sm" onClick={onDone}>Done</Button>
              </div>
            </div>
          )
        )}
      </CardContent>
    </Card>
  );
}

export function StepIndicator({ steps, current }: { steps: string[]; current: number }) {
  return (
    <div className="flex items-center gap-2 mt-1">
      {steps.map((s, i) => (
        <div key={i} className="flex items-center gap-2">
          <span className={`text-xs px-2 py-0.5 rounded-full ${i === current ? "bg-primary text-on-primary" : i < current ? "bg-green-100 text-green-700" : "bg-surface-2 text-on-surface-variant"}`}>
            {s}
          </span>
          {i < steps.length - 1 && <span className="text-on-surface-variant">›</span>}
        </div>
      ))}
    </div>
  );
}
