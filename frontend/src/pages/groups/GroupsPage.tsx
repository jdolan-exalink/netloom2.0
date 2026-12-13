import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { QueryState } from "@/components/ui/page-state";
import { Loader2, Plus, Search } from "lucide-react";
import { groupsApi, networksApi } from "@/api/networks";
import { peersApi } from "@/api/peers";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { cn } from "@/lib/utils";
import type { Network, PeerGroup } from "@/types/network";
import { ConfirmDialog } from "@/pages/devices/ConfirmDialog";
import { GroupDetail, type GroupDetailAction, type GroupDetailTab } from "./GroupDetail";
import { GroupsStats, type GroupFilter } from "./GroupsStats";
import { GroupsTable, type GroupRowAction } from "./GroupsTable";

const schema = z.object({
  name: z.string().min(1, "Ingresá un nombre"),
  description: z.string().optional(),
});
type FormData = z.infer<typeof schema>;

const FILTERS: Array<{ key: GroupFilter; label: string }> = [
  { key: "all", label: "Todos" },
  { key: "with", label: "Con equipos" },
  { key: "empty", label: "Sin equipos" },
];

export function GroupsPage() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<GroupFilter>("all");
  const [selected, setSelected] = useState<PeerGroup | null>(null);
  const [detailTab, setDetailTab] = useState<GroupDetailTab>("members");
  const [showCreateDialog, setShowCreateDialog] = useState(false);

  const [addPeersGroupId, setAddPeersGroupId] = useState<number | null>(null);
  const [selectedPeerIds, setSelectedPeerIds] = useState<Set<number>>(new Set());
  const [deleteGroup, setDeleteGroup] = useState<PeerGroup | null>(null);

  // ── Add-network dialog state ──────────────────────────────────────────────
  const [addNetworkGroupId, setAddNetworkGroupId] = useState<number | null>(null);
  const [netName, setNetName] = useState("");
  const [netSubnet, setNetSubnet] = useState("");
  const [netDesc, setNetDesc] = useState("");
  const [netPeerId, setNetPeerId] = useState("");
  const [netError, setNetError] = useState("");

  // ── Assign destination network dialog state ───────────────────────────────
  const [assignNetworkGroupId, setAssignNetworkGroupId] = useState<number | null>(null);
  const [assignNetworkId, setAssignNetworkId] = useState<string>("");
  const [assignNetworkAction, setAssignNetworkAction] = useState<"allow" | "deny">("allow");
  const [assignNetworkError, setAssignNetworkError] = useState("");

  const groupsQuery = useQuery({
    queryKey: ["groups"],
    queryFn: () => groupsApi.list().then((r) => r.data),
  });
  const groups = groupsQuery.data ?? [];

  const { data: peers = [] } = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
  });

  const { data: networks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });

  const { data: existingMembers = [] } = useQuery({
    queryKey: ["group-members", addPeersGroupId],
    queryFn: () => addPeersGroupId ? groupsApi.getMembers(addPeersGroupId).then((r) => r.data) : [],
    enabled: addPeersGroupId !== null,
  });

  // ── Forms ────────────────────────────────────────────────────────────────
  const { register, handleSubmit, formState: { errors, isSubmitting }, reset } = useForm<FormData>({
    resolver: zodResolver(schema),
  });

  // ── Mutations ────────────────────────────────────────────────────────────
  const create = useMutation({
    mutationFn: (data: FormData) => groupsApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["groups"] });
      setShowCreateDialog(false);
      reset();
    },
  });

  const del = useMutation({
    mutationFn: (id: number) => groupsApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["groups"] });
      setDeleteGroup(null);
      setSelected(null);
    },
  });

  const addMember = useMutation({
    mutationFn: ({ groupId, peerIds }: { groupId: number; peerIds: number[] }) =>
      groupsApi.addMembers(groupId, peerIds),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["groups"] });
      qc.invalidateQueries({ queryKey: ["group-members"] });
      setAddPeersGroupId(null);
      setSelectedPeerIds(new Set());
    },
  });

  const assignNetworkToGroup = useMutation({
    mutationFn: ({ groupId, data }: { groupId: number; data: { network_id: number; action: string } }) =>
      groupsApi.assignNetwork(groupId, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["group-networks"] });
      qc.invalidateQueries({ queryKey: ["groups"] });
      setAssignNetworkGroupId(null);
      setAssignNetworkId("");
      setAssignNetworkAction("allow");
      setAssignNetworkError("");
    },
    onError: (err: unknown) => setAssignNetworkError(detailOf(err, "Error al asignar red")),
  });

  const createNetwork = useMutation({
    mutationFn: (data: { name: string; subnet: string; description?: string; peer_id?: number }) =>
      networksApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setAddNetworkGroupId(null);
      setNetName(""); setNetSubnet(""); setNetDesc(""); setNetPeerId(""); setNetError("");
    },
    onError: (err: unknown) => setNetError(detailOf(err, "Error al crear la red")),
  });

  // ── Derived ──────────────────────────────────────────────────────────────
  const q = search.trim().toLowerCase();
  const shown = groups.filter((g) => {
    if (filter === "with" && g.member_count === 0) return false;
    if (filter === "empty" && g.member_count > 0) return false;
    if (!q) return true;
    return [g.name, g.description].filter(Boolean).some((v) => v!.toLowerCase().includes(q));
  });
  const liveSelected = selected ? (groups.find((g) => g.id === selected.id) ?? selected) : null;

  const existingMemberIds = new Set(existingMembers.map((m) => m.peer_id));
  const availablePeers = peers.filter((p) => !p.is_system && p.peer_type !== "server" && !existingMemberIds.has(p.id));

  const openAddPeers = (groupId: number) => {
    setAddPeersGroupId(groupId);
    setSelectedPeerIds(new Set());
  };

  const openAssignNetwork = (groupId: number) => {
    setAssignNetworkGroupId(groupId);
    setAssignNetworkId("");
    setAssignNetworkAction("allow");
    setAssignNetworkError("");
  };

  const openAddNetwork = (groupId: number) => {
    setAddNetworkGroupId(groupId);
    setNetName(""); setNetSubnet(""); setNetDesc(""); setNetPeerId(""); setNetError("");
  };

  const handleRowAction = (group: PeerGroup, action: GroupRowAction) => {
    if (action === "members") openAddPeers(group.id);
    else if (action === "assignNetwork") openAssignNetwork(group.id);
    else if (action === "delete") setDeleteGroup(group);
  };

  const handleDetailAction = (group: PeerGroup, action: GroupDetailAction) => {
    if (action === "members") openAddPeers(group.id);
    else if (action === "assignNetwork") openAssignNetwork(group.id);
    else if (action === "addNetwork") openAddNetwork(group.id);
  };

  const togglePeer = (peerId: number) => {
    setSelectedPeerIds((prev) => {
      const next = new Set(prev);
      if (next.has(peerId)) next.delete(peerId);
      else next.add(peerId);
      return next;
    });
  };

  const handleCreateNetwork = () => {
    setNetError("");
    if (!netName.trim()) { setNetError("El nombre es requerido"); return; }
    if (!/^\d+\.\d+\.\d+\.\d+\/\d+$/.test(netSubnet.trim())) { setNetError("Subred inválida — usá el formato CIDR (ej: 10.1.1.0/24)"); return; }
    createNetwork.mutate({
      name: netName.trim(),
      subnet: netSubnet.trim(),
      description: netDesc.trim() || undefined,
      peer_id: netPeerId && netPeerId !== "__none__" ? parseInt(netPeerId) : undefined,
    });
  };

  const gatewayPeers = existingMembers.filter((m) => m.peer_type === "branch_office" || m.peer_type === "server");

  return (
    <div className="flex flex-col gap-5">
      <GroupsStats groups={groups} networks={networks} filter={filter} onFilter={setFilter} />

      {/* ── Toolbar ────────────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2.5">
        <label className="relative flex min-w-0 flex-[1_1_260px] items-center sm:max-w-sm">
          <span className="sr-only">Buscar grupos</span>
          <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
          <input
            type="search"
            aria-label="Buscar grupos"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Buscar por nombre o descripción…"
            className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
          />
        </label>
        <div role="group" aria-label="Filtrar grupos" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => {
            const active = f.key === filter;
            const count = groups.filter((g) => (f.key === "with" ? g.member_count > 0 : f.key === "empty" ? g.member_count === 0 : true)).length;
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
        <button
          type="button"
          onClick={() => setShowCreateDialog(true)}
          className="ml-auto flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary"
        >
          <Plus className="size-4" aria-hidden />
          Crear grupo
        </button>
      </div>

      {/* ── List ───────────────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <QueryState query={groupsQuery}>
        {shown.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
            <p className="text-sm text-on-surface-variant">
              {groups.length === 0 ? "No hay grupos configurados" : "No hay grupos que coincidan"}
            </p>
            {groups.length === 0 && (
              <p className="text-xs text-on-surface-variant/70">Creá un grupo para empezar a definir políticas de acceso</p>
            )}
          </div>
        ) : (
          <GroupsTable groups={shown} selectedId={liveSelected?.id ?? null} onSelect={(g) => { setSelected(g); setDetailTab("members"); }} onAction={handleRowAction} />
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
            <GroupDetail
              embedded
              group={liveSelected}
              networks={networks}
              tab={detailTab}
              onTabChange={setDetailTab}
              onAction={handleDetailAction}
            />
          </DialogContent>
        </Dialog>
      )}

      {/* ── Create group ───────────────────────────────────────────────────── */}
      <Dialog open={showCreateDialog} onOpenChange={setShowCreateDialog}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Crear grupo</DialogTitle>
            <DialogDescription>
              Un grupo es un perfil de acceso: agrupa equipos que comparten las mismas reglas de red.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSubmit((d) => create.mutate(d))} className="space-y-4">
            <div>
              <Label htmlFor="group-name">Nombre</Label>
              <Input id="group-name" placeholder="soporte" {...register("name")} className="mt-1" />
              {errors.name && <p className="mt-1 text-xs text-danger">{errors.name.message}</p>}
            </div>
            <div>
              <Label htmlFor="group-description">Descripción</Label>
              <Input id="group-description" placeholder="Opcional" {...register("description")} className="mt-1" />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setShowCreateDialog(false)}>
                Cancelar
              </Button>
              <Button type="submit" disabled={isSubmitting || create.isPending}>
                {(isSubmitting || create.isPending) && <Loader2 className="h-4 w-4 mr-2 animate-spin" aria-hidden />}
                Crear grupo
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* ── Add peers ──────────────────────────────────────────────────────── */}
      <Dialog open={addPeersGroupId !== null} onOpenChange={(open) => { if (!open) { setAddPeersGroupId(null); setSelectedPeerIds(new Set()); } }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Agregar equipos al grupo</DialogTitle>
            <DialogDescription>Seleccioná uno o más equipos para agregarlos.</DialogDescription>
          </DialogHeader>
          <div className="max-h-72 space-y-1 overflow-y-auto py-2">
            {availablePeers.length === 0 ? (
              <p className="py-2 text-sm text-on-surface-variant">No hay equipos disponibles para agregar.</p>
            ) : (
              availablePeers.map((p) => (
                <label key={p.id} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-m3-md px-2 hover:bg-surface-2">
                  <input
                    type="checkbox"
                    className="size-4 accent-(--md-primary)"
                    checked={selectedPeerIds.has(p.id)}
                    onChange={() => togglePeer(p.id)}
                  />
                  <span className="text-sm font-semibold text-on-surface">{p.name}</span>
                  <span className="ml-auto font-mono text-xs text-on-surface-variant">{p.assigned_ip}</span>
                </label>
              ))
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setAddPeersGroupId(null); setSelectedPeerIds(new Set()); }}>
              Cancelar
            </Button>
            <Button
              disabled={selectedPeerIds.size === 0 || addMember.isPending}
              onClick={() => {
                if (addPeersGroupId) addMember.mutate({ groupId: addPeersGroupId, peerIds: [...selectedPeerIds] });
              }}
            >
              {addMember.isPending ? "Agregando…" : `Agregar ${selectedPeerIds.size || ""}`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Create network for the group ───────────────────────────────────── */}
      <Dialog open={addNetworkGroupId !== null} onOpenChange={(open) => {
        if (!open) { setAddNetworkGroupId(null); setNetName(""); setNetSubnet(""); setNetDesc(""); setNetPeerId(""); setNetError(""); }
      }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Agregar red al grupo</DialogTitle>
            <DialogDescription>
              La red quedará asociada al equipo gateway y formará parte del alcance de políticas de este grupo.
              Al crearla, el grupo All queda con acceso por defecto: revisá Firewall si está activo.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1">
              <Label htmlFor="net-name">Nombre de la red</Label>
              <Input id="net-name" placeholder="Ej: Planta Exalink" value={netName} onChange={(e) => setNetName(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-subnet">Subred (CIDR)</Label>
              <Input id="net-subnet" placeholder="Ej: 10.1.1.0/24" value={netSubnet} onChange={(e) => setNetSubnet(e.target.value)} className="font-mono" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-desc">Descripción</Label>
              <Input id="net-desc" placeholder="Opcional" value={netDesc} onChange={(e) => setNetDesc(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>Equipo gateway</Label>
              <Select value={netPeerId} onValueChange={setNetPeerId}>
                <SelectTrigger>
                  <SelectValue placeholder="Ninguno (red global)" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none__">Ninguno (red global — aplica a todos los grupos)</SelectItem>
                  {gatewayPeers.map((m) => (
                    <SelectItem key={m.peer_id} value={String(m.peer_id)}>
                      <div className="flex items-center gap-2">
                        <span className="font-medium">{m.peer_name}</span>
                        <span className="font-mono text-xs text-on-surface-variant">{m.assigned_ip}</span>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-on-surface-variant">
                Al elegir un equipo gateway, la red pertenece a este grupo. Sin gateway, la red es global.
              </p>
            </div>
            {netError && <p className="text-xs text-danger">{netError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddNetworkGroupId(null)}>Cancelar</Button>
            <Button onClick={handleCreateNetwork} disabled={createNetwork.isPending}>
              {createNetwork.isPending ? "Creando…" : "Crear red"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Assign destination network ─────────────────────────────────────── */}
      <Dialog open={assignNetworkGroupId !== null} onOpenChange={(open) => {
        if (!open) { setAssignNetworkGroupId(null); setAssignNetworkId(""); setAssignNetworkAction("allow"); setAssignNetworkError(""); }
      }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Asignar red de destino</DialogTitle>
            <DialogDescription>
              Redes específicas asignadas a este grupo. Controla qué redes pueden acceder los equipos del grupo.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1">
              <Label>Red de destino</Label>
              <Select value={assignNetworkId} onValueChange={setAssignNetworkId}>
                <SelectTrigger>
                  <SelectValue placeholder="Seleccioná una red…" />
                </SelectTrigger>
                <SelectContent>
                  {networks.map((n: Network) => (
                    <SelectItem key={n.id} value={String(n.id)}>
                      <div className="flex items-center gap-2">
                        <span className="font-medium">{n.name}</span>
                        <code className="font-mono text-xs text-on-surface-variant">{n.subnet}</code>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label>Acción</Label>
              <Select value={assignNetworkAction} onValueChange={(v) => setAssignNetworkAction(v as "allow" | "deny")}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="allow">Permitir acceso</SelectItem>
                  <SelectItem value="deny">Denegar acceso</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {assignNetworkError && <p className="text-xs text-danger">{assignNetworkError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAssignNetworkGroupId(null)}>Cancelar</Button>
            <Button
              disabled={!assignNetworkId || assignNetworkToGroup.isPending}
              onClick={() => {
                if (assignNetworkGroupId && assignNetworkId) {
                  assignNetworkToGroup.mutate({
                    groupId: assignNetworkGroupId,
                    data: { network_id: parseInt(assignNetworkId), action: assignNetworkAction },
                  });
                }
              }}
            >
              {assignNetworkToGroup.isPending ? "Asignando…" : "Asignar red"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Delete group ───────────────────────────────────────────────────── */}
      <ConfirmDialog
        open={!!deleteGroup}
        danger
        busy={del.isPending}
        title={`¿Eliminar el grupo ${deleteGroup?.name ?? ""}?`}
        body="Se quitan sus equipos y sus redes de destino. Las reglas que usen este grupo dejan de tener efecto. No se borran los equipos."
        action="Eliminar grupo"
        onConfirm={() => deleteGroup && del.mutate(deleteGroup.id)}
        onCancel={() => setDeleteGroup(null)}
      />
    </div>
  );
}

function detailOf(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return detail ?? fallback;
}
