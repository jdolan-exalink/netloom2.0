import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { QueryState } from "@/components/ui/page-state";
import { isAxiosError } from "axios";
import { CheckCircle2, Plus, Search, Shield } from "lucide-react";
import { Link } from "react-router-dom";
import { networksApi, peersApi } from "@/api/networks";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { cn } from "@/lib/utils";
import type { Network } from "@/types/network";
import type { Peer } from "@/types/peer";
import { ConfirmDialog } from "@/pages/devices/ConfirmDialog";
import { NetworkDetail, type NetworkDetailAction, type NetworkDetailTab } from "./NetworkDetail";
import { NetworksStats, type NetworkFilter } from "./NetworksStats";
import { NetworksTable, type NetworkRowAction } from "./NetworksTable";

const schema = z.object({
  name: z.string().min(1, "Ingresá un nombre"),
  subnet: z.string().regex(/^\d+\.\d+\.\d+\.\d+\/\d+$/, "Usá el formato CIDR (ej: 192.168.1.0/24)"),
  description: z.string().optional(),
  network_type: z.enum(["lan", "vpn"]).default("lan"),
  is_default: z.boolean().default(false),
  nat_enabled: z.boolean().default(true),
  peer_id: z.number().nullable().optional(),
  gateway_ip: z.string().optional(),
});
type FormData = z.infer<typeof schema>;

const FILTERS: Array<{ key: NetworkFilter; label: string }> = [
  { key: "all", label: "Todas" },
  { key: "lan", label: "LAN" },
  { key: "vpn", label: "VPN" },
];

function errorText(error: unknown) {
  if (!error) return "";
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    return typeof detail === "string" ? detail : error.message;
  }
  return String(error);
}

export function NetworksPage() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<NetworkFilter>("all");
  const [selected, setSelected] = useState<Network | null>(null);
  const [detailTab, setDetailTab] = useState<NetworkDetailTab>("summary");
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [addPeerNetworkId, setAddPeerNetworkId] = useState<number | null>(null);
  const [selectedPeerId, setSelectedPeerId] = useState<number | null>(null);
  const [deleteNetwork, setDeleteNetwork] = useState<Network | null>(null);
  const [natBusyId, setNatBusyId] = useState<number | null>(null);
  const [rowError, setRowError] = useState("");

  const networksQuery = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });
  const networks = networksQuery.data ?? [];

  const { data: allPeers = [] } = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
  });

  const create = useMutation({
    mutationFn: (data: FormData) => networksApi.create({ ...data, gateway_ip: data.gateway_ip || null }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setShowCreateDialog(false);
      createForm.reset();
    },
  });

  const remove = useMutation({
    mutationFn: (id: number) => networksApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setDeleteNetwork(null);
      setSelected(null);
    },
    onError: (err: unknown) => setRowError(errorText(err)),
  });

  const toggleNat = useMutation({
    mutationFn: ({ id, nat_enabled }: { id: number; nat_enabled: boolean }) => networksApi.update(id, { nat_enabled }),
    onMutate: ({ id }) => setNatBusyId(id),
    onSettled: () => setNatBusyId(null),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["networks"] }),
    onError: (err: unknown) => setRowError(errorText(err)),
  });

  const addPeer = useMutation({
    mutationFn: ({ networkId, peerId }: { networkId: number; peerId: number }) => networksApi.addPeer(networkId, peerId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setAddPeerNetworkId(null);
      setSelectedPeerId(null);
    },
    onError: (err: unknown) => setRowError(errorText(err)),
  });

  const applyChanges = useMutation({
    mutationFn: () => networksApi.apply(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      qc.invalidateQueries({ queryKey: ["peers"] });
    },
  });

  const createForm = useForm<FormData>({
    resolver: zodResolver(schema),
    defaultValues: { network_type: "lan", nat_enabled: true },
  });

  // ── Derived ──────────────────────────────────────────────────────────────
  const q = search.trim().toLowerCase();
  const shown = networks.filter((n) => {
    if (filter !== "all" && n.network_type !== filter) return false;
    if (!q) return true;
    return [n.name, n.subnet, n.description ?? ""].some((v) => v.toLowerCase().includes(q));
  });
  const liveSelected = selected ? (networks.find((n) => n.id === selected.id) ?? selected) : null;
  const selectedForAdd = networks.find((n) => n.id === addPeerNetworkId) ?? null;
  const assignedPeerIds = (selectedForAdd?.peers ?? []).map((p) => p.id);
  const availablePeers = allPeers.filter((p) => !assignedPeerIds.includes(p.id));

  const openDetail = (network: Network, tab: NetworkDetailTab = "summary") => {
    setSelected(network);
    setDetailTab(tab);
  };

  const handleRowAction = (network: Network, action: NetworkRowAction) => {
    setRowError("");
    if (action === "addPeer") {
      setAddPeerNetworkId(network.id);
      setSelectedPeerId(null);
    } else {
      setDeleteNetwork(network);
    }
  };

  const handleDetailAction = (network: Network, action: NetworkDetailAction) => {
    setRowError("");
    if (action === "addPeer") {
      setAddPeerNetworkId(network.id);
      setSelectedPeerId(null);
    }
  };

  return (
    <div className="flex flex-col gap-5">
      <NetworksStats networks={networks} filter={filter} onFilter={setFilter} />

      {/* ── Toolbar ────────────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2.5">
        <label className="relative flex min-w-0 flex-[1_1_260px] items-center sm:max-w-sm">
          <span className="sr-only">Buscar redes</span>
          <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
          <input
            type="search"
            aria-label="Buscar redes"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Buscar por nombre o subred…"
            className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
          />
        </label>
        <div role="group" aria-label="Filtrar redes" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => {
            const active = f.key === filter;
            const count = networks.filter((n) => (f.key === "all" ? true : n.network_type === f.key)).length;
            return (
              <button
                key={f.key}
                type="button"
                aria-pressed={active}
                onClick={() => setFilter(f.key)}
                className={cn(
                  "flex min-h-11 items-center gap-2 rounded-full border px-4 text-sm font-semibold",
                  active
                    ? "border-primary-container bg-primary-container text-on-primary-container"
                    : "border-outline-variant bg-surface-1 text-on-surface-variant hover:text-on-surface",
                )}
              >
                {f.label}
                <span className="font-mono text-xs opacity-80">{count}</span>
              </button>
            );
          })}
        </div>

        <div className="ml-auto flex items-center gap-2">
          <Link
            to="/routes"
            className="hidden min-h-11 items-center rounded-full border border-outline-variant px-4 text-sm font-semibold text-on-surface-variant hover:text-on-surface sm:flex"
          >
            Ver rutas
          </Link>
          <Button
            variant="outline"
            onClick={() => applyChanges.mutate()}
            disabled={applyChanges.isPending}
            className="rounded-full"
          >
            {applyChanges.isPending ? (
              "Aplicando…"
            ) : (
              <span className="flex items-center gap-2"><CheckCircle2 className="h-4 w-4" aria-hidden />Aplicar cambios</span>
            )}
          </Button>
          <button
            type="button"
            onClick={() => setShowCreateDialog(true)}
            className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary"
          >
            <Plus className="size-4" aria-hidden />
            Nueva red
          </button>
        </div>
      </div>

      {applyChanges.isError && <p role="alert" className="text-sm text-danger">{errorText(applyChanges.error)}</p>}
      {rowError && <p role="alert" className="text-sm text-danger">{rowError}</p>}

      {/* ── List ───────────────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <QueryState query={networksQuery}>
        {shown.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
            <p className="text-sm text-on-surface-variant">
              {networks.length === 0 ? "No hay redes registradas" : "No hay redes que coincidan"}
            </p>
            {networks.length === 0 && (
              <p className="text-xs text-on-surface-variant/70">
                Creá un Sitio con subredes remotas o agregá una red a mano.
              </p>
            )}
          </div>
        ) : (
          <NetworksTable
            networks={shown}
            peers={allPeers}
            selectedId={liveSelected?.id ?? null}
            onSelect={(n) => openDetail(n)}
            onAction={handleRowAction}
            onToggleNat={(n, enabled) => toggleNat.mutate({ id: n.id, nat_enabled: enabled })}
            natBusyId={natBusyId}
          />
        )}
        </QueryState>
      </section>

      {/* ── Detail popup ───────────────────────────────────────────────────── */}
      {liveSelected && (
        <Dialog open onOpenChange={(v) => { if (!v) setSelected(null); }}>
          <DialogContent className="max-h-[90dvh] max-w-3xl overflow-y-auto" aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle className="sr-only">{liveSelected.name}</DialogTitle>
            </DialogHeader>
            <NetworkDetail
              key={liveSelected.id}
              embedded
              network={liveSelected}
              peers={allPeers}
              tab={detailTab}
              onTabChange={setDetailTab}
              onAction={handleDetailAction}
            />
          </DialogContent>
        </Dialog>
      )}

      {/* ── Create ─────────────────────────────────────────────────────────── */}
      <Dialog open={showCreateDialog} onOpenChange={setShowCreateDialog}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Nueva red</DialogTitle>
            <DialogDescription>
              Las redes con gateway crean su ruta automáticamente. Sin gateway ni conexión directa queda pendiente.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={createForm.handleSubmit((d) => create.mutate(d))} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="net-name">Nombre</Label>
              <Input id="net-name" placeholder="Planta Principal" {...createForm.register("name")} />
              {createForm.formState.errors.name && (
                <p className="text-xs text-danger">{createForm.formState.errors.name.message}</p>
              )}
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-subnet">Subred (CIDR)</Label>
              <Input id="net-subnet" placeholder="192.168.1.0/24" className="font-mono" {...createForm.register("subnet")} />
              {createForm.formState.errors.subnet && (
                <p className="text-xs text-danger">{createForm.formState.errors.subnet.message}</p>
              )}
            </div>
            <div className="space-y-1">
              <Label>Tipo</Label>
              <Select
                value={createForm.watch("network_type")}
                onValueChange={(v) => createForm.setValue("network_type", v as "lan" | "vpn")}
              >
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="lan">LAN</SelectItem>
                  <SelectItem value="vpn">VPN</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-desc">Descripción</Label>
              <Input id="net-desc" placeholder="Opcional" {...createForm.register("description")} />
            </div>

            <div className="col-span-1 flex items-center gap-3 py-1 sm:col-span-2">
              <Switch
                id="nat_enabled"
                checked={createForm.watch("nat_enabled") ?? true}
                onCheckedChange={(v) => createForm.setValue("nat_enabled", v)}
              />
              <div>
                <Label htmlFor="nat_enabled" className="cursor-pointer">NAT habilitado</Label>
                <p className="text-xs text-on-surface-variant">
                  Desactivar si los clientes VPN deben llegar con su IP real (ej: telefonía IP, rutas estáticas de ambos lados).
                </p>
              </div>
            </div>

            <div className="space-y-1">
              <Label>Gateway de sucursal</Label>
              <Select
                value={createForm.watch("peer_id")?.toString() ?? "none"}
                onValueChange={(v) => {
                  createForm.setValue("peer_id", v === "none" ? null : Number(v));
                  if (v !== "none") createForm.setValue("gateway_ip", "");
                }}
              >
                <SelectTrigger><SelectValue placeholder="Red conectada / gateway IP" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Red conectada / gateway IP</SelectItem>
                  {allPeers.filter((p) => p.peer_type === "branch_office" || p.is_system).map((p) => (
                    <SelectItem key={p.id} value={String(p.id)}>{p.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-gateway-ip">O IP de siguiente salto</Label>
              <Input
                id="net-gateway-ip"
                placeholder="192.168.70.1"
                disabled={createForm.watch("peer_id") != null}
                {...createForm.register("gateway_ip")}
              />
            </div>

            <p className="col-span-1 flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-on-surface-variant sm:col-span-2">
              <Shield className="h-3.5 w-3.5 mt-0.5 shrink-0 text-warning" aria-hidden />
              <span>
                Al crear la red, el grupo <strong>All</strong> queda con acceso por defecto.
                Si el firewall está activo, revisá o ajustá los accesos en <strong>Firewall → Matriz</strong> o <strong>Reglas</strong>.
              </span>
            </p>

            {create.error && (
              <p className="col-span-1 text-sm text-danger sm:col-span-2" role="alert">{errorText(create.error)}</p>
            )}

            <div className="col-span-1 flex justify-end gap-2 sm:col-span-2">
              <Button type="button" variant="outline" onClick={() => setShowCreateDialog(false)}>
                Cancelar
              </Button>
              <Button type="submit" disabled={create.isPending}>
                {create.isPending ? "Creando…" : "Crear red"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      {/* ── Add device ─────────────────────────────────────────────────────── */}
      <Dialog
        open={addPeerNetworkId !== null}
        onOpenChange={(open) => { if (!open) { setAddPeerNetworkId(null); setSelectedPeerId(null); } }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Agregar equipo a la red</DialogTitle>
            <DialogDescription>
              {selectedForAdd ? `Elegí el equipo que querés agregar a ${selectedForAdd.name}.` : "Seleccioná el equipo."}
            </DialogDescription>
          </DialogHeader>
          <div className="py-2">
            <Select value={selectedPeerId?.toString() ?? ""} onValueChange={(v) => setSelectedPeerId(parseInt(v))}>
              <SelectTrigger>
                <SelectValue placeholder="Elegir equipo…" />
              </SelectTrigger>
              <SelectContent>
                {availablePeers.map((p: Peer) => (
                  <SelectItem key={p.id} value={p.id.toString()}>
                    <div className="flex items-center gap-2">
                      <span>{p.name}</span>
                      <Badge variant="outline" className="text-[10px]">{p.peer_type}</Badge>
                      <span className="font-mono text-xs text-on-surface-variant">{p.assigned_ip}</span>
                    </div>
                  </SelectItem>
                ))}
                {availablePeers.length === 0 && (
                  <p className="px-3 py-2 text-sm text-on-surface-variant">No hay equipos disponibles.</p>
                )}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setAddPeerNetworkId(null); setSelectedPeerId(null); }}>
              Cancelar
            </Button>
            <Button
              onClick={() => addPeerNetworkId && selectedPeerId && addPeer.mutate({ networkId: addPeerNetworkId, peerId: selectedPeerId })}
              disabled={!selectedPeerId || addPeer.isPending}
            >
              {addPeer.isPending ? "Agregando…" : "Agregar"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Delete ─────────────────────────────────────────────────────────── */}
      <ConfirmDialog
        open={!!deleteNetwork}
        danger
        busy={remove.isPending}
        title={`¿Eliminar la red ${deleteNetwork?.name ?? ""}?`}
        body="Se quita su ruta y el acceso de los equipos a esa red. No se borran los equipos ni los sitios."
        action="Eliminar red"
        onConfirm={() => deleteNetwork && remove.mutate(deleteNetwork.id)}
        onCancel={() => setDeleteNetwork(null)}
      />
    </div>
  );
}
