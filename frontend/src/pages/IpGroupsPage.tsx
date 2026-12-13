import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { ipGroupsApi } from "@/api/ip-groups";
import { networksApi } from "@/api/networks";
import { errorText } from "@/pages/sync/errors";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Plus, Trash2, Edit, Server, MapPin, X } from "lucide-react";
import type { IpGroup, IpGroupEntry, IpGroupEntryInput, ResourceProtocol } from "@/types/ip-group";
import type { Network } from "@/types/network";

interface EntryDraft {
  ip_address: string;
  label: string;
  protocol: ResourceProtocol;
  port_start: string;
  port_end: string;
}

const EMPTY_DRAFT: EntryDraft = { ip_address: "", label: "", protocol: "tcp", port_start: "", port_end: "" };

function draftToPayload(draft: EntryDraft): { entry: IpGroupEntryInput; error?: string } {
  const ip = draft.ip_address.trim();
  if (!ip) return { entry: { ip_address: "" }, error: "Ingresá una IP o un CIDR" };
  const start = draft.port_start.trim();
  const end = draft.port_end.trim() || start;
  if (!start) return { entry: { ip_address: ip, label: draft.label.trim() || null } };

  const from = Number(start);
  const to = Number(end);
  if (!Number.isInteger(from) || !Number.isInteger(to)) return { entry: { ip_address: "" }, error: "El puerto debe ser un número" };
  if (from < 1 || to > 65535) return { entry: { ip_address: "" }, error: "Los puertos van de 1 a 65535" };
  if (from > to) return { entry: { ip_address: "" }, error: "El puerto inicial no puede ser mayor que el final" };
  return {
    entry: { ip_address: ip, protocol: draft.protocol, port_start: from, port_end: to, label: draft.label.trim() || null },
  };
}

function EntryDraftForm({
  draft,
  onChange,
  onSubmit,
  error,
  disabled,
}: {
  draft: EntryDraft;
  onChange: (next: EntryDraft) => void;
  onSubmit: () => void;
  error: string;
  disabled?: boolean;
}) {
  const field = "min-h-9 rounded-md border border-outline-variant bg-surface px-3 text-sm text-on-surface";
  const hasPort = draft.port_start.trim().length > 0;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <Label htmlFor="entry-ip" className="text-xs">IP o CIDR</Label>
          <Input
            id="entry-ip"
            value={draft.ip_address}
            onChange={(e) => onChange({ ...draft, ip_address: e.target.value })}
            placeholder="192.168.70.4"
            className={field}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-port" className="text-xs">Puerto</Label>
          <Input
            id="entry-port"
            value={draft.port_start}
            onChange={(e) => onChange({ ...draft, port_start: e.target.value })}
            placeholder="todos"
            inputMode="numeric"
            className={`${field} w-24`}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-port-end" className="text-xs">Hasta</Label>
          <Input
            id="entry-port-end"
            value={draft.port_end}
            onChange={(e) => onChange({ ...draft, port_end: e.target.value })}
            placeholder="—"
            inputMode="numeric"
            className={`${field} w-24`}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-protocol" className="text-xs">Protocolo</Label>
          <Select
            value={draft.protocol}
            onValueChange={(v) => onChange({ ...draft, protocol: v as ResourceProtocol })}
            disabled={!hasPort}
          >
            <SelectTrigger id="entry-protocol" className="w-28">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="tcp">TCP</SelectItem>
              <SelectItem value="udp">UDP</SelectItem>
              <SelectItem value="both">Ambos</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="entry-label" className="text-xs">Nombre</Label>
          <Input
            id="entry-label"
            value={draft.label}
            onChange={(e) => onChange({ ...draft, label: e.target.value })}
            placeholder="db"
            className={`${field} w-28`}
          />
        </div>
        <Button size="sm" onClick={onSubmit} disabled={disabled} aria-label="Agregar destino">
          <Plus className="h-4 w-4" />
        </Button>
      </div>
      {error && <p className="text-xs text-danger">{error}</p>}
      <p className="text-xs text-on-surface-variant">
        Sin puerto: la IP o subred completa, en todos los puertos. Con puerto: solo ese puerto o rango, en el protocolo elegido.
      </p>
    </div>
  );
}

function EntryRow({ entry, onDelete, deleting }: { entry: IpGroupEntry; onDelete: () => void; deleting?: boolean }) {
  return (
    <div className="flex items-center gap-2 text-sm bg-surface-2/30 rounded-md px-3 py-1.5">
      <Server className="h-3 w-3 text-on-surface-variant shrink-0" />
      <code className="font-mono text-xs">{entry.ip_address}</code>
      {entry.port_label ? (
        <Badge variant="outline" className="text-xs py-0 font-mono">{entry.port_label}</Badge>
      ) : (
        <span className="text-[11px] text-on-surface-variant">todos los puertos</span>
      )}
      {entry.label && <Badge variant="secondary" className="text-xs py-0">{entry.label}</Badge>}
      <button
        onClick={onDelete}
        disabled={deleting}
        aria-label={`Eliminar ${entry.ip_address}`}
        className="ml-auto grid h-8 w-8 place-items-center rounded-full text-on-surface-variant hover:bg-danger/10 hover:text-danger disabled:opacity-50"
      >
        <X className="h-4 w-4" aria-hidden="true" />
      </button>
    </div>
  );
}

export function IpGroupsPage() {
  const qc = useQueryClient();
  const [entryToDelete, setEntryToDelete] = useState<{ groupId: number; entry: IpGroupEntry } | null>(null);

  const { data: ipGroups = [], isLoading } = useQuery({
    queryKey: ["ip-groups"],
    queryFn: () => ipGroupsApi.list().then((r) => r.data),
  });

  const { data: networks = [] } = useQuery({
    queryKey: ["networks"],
    queryFn: () => networksApi.list().then((r) => r.data),
  });

  // ── Dialogs ──
  const [showCreate, setShowCreate] = useState(false);
  const [viewingGroup, setViewingGroup] = useState<IpGroup | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState<IpGroup | null>(null);

  // ── Create form ──
  const [newName, setNewName] = useState("");
  const [newNetworkId, setNewNetworkId] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [newEntries, setNewEntries] = useState<IpGroupEntryInput[]>([]);
  const [newDraft, setNewDraft] = useState<EntryDraft>(EMPTY_DRAFT);
  const [newDraftError, setNewDraftError] = useState("");

  // ── Detail (viewing) form ──
  const [detailDraft, setDetailDraft] = useState<EntryDraft>(EMPTY_DRAFT);
  const [detailDraftError, setDetailDraftError] = useState("");

  // ── Mutations ──
  const createMutation = useMutation({
    mutationFn: (data: Parameters<typeof ipGroupsApi.create>[0]) => ipGroupsApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      resetCreateForm();
      setShowCreate(false);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) => ipGroupsApi.delete(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      setDeleteConfirm(null);
    },
  });

  const addEntryMutation = useMutation({
    mutationFn: ({ groupId, entry }: { groupId: number; entry: IpGroupEntryInput }) =>
      ipGroupsApi.addEntry(groupId, entry),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ip-groups"] });
      setDetailDraft(EMPTY_DRAFT);
      setDetailDraftError("");
    },
    onError: (err) => setDetailDraftError(errorText(err)),
  });

  const deleteEntryMutation = useMutation({
    mutationFn: ({ groupId, entryId }: { groupId: number; entryId: number }) =>
      ipGroupsApi.deleteEntry(groupId, entryId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ip-groups"] }),
  });

  const resetCreateForm = () => {
    setNewName("");
    setNewNetworkId("");
    setNewDescription("");
    setNewEntries([]);
    setNewDraft(EMPTY_DRAFT);
    setNewDraftError("");
  };

  const handleAddEntryToForm = () => {
    const { entry, error } = draftToPayload(newDraft);
    if (error) {
      setNewDraftError(error);
      return;
    }
    if (newEntries.some((e) => e.ip_address === entry.ip_address && (e.port_start ?? null) === (entry.port_start ?? null))) {
      setNewDraftError("Ese destino ya está en la lista");
      return;
    }
    setNewDraftError("");
    setNewEntries((prev) => [...prev, entry]);
    setNewDraft(EMPTY_DRAFT);
  };

  const handleCreate = () => {
    if (!newName || !newNetworkId) return;
    createMutation.mutate({
      name: newName,
      network_id: parseInt(newNetworkId),
      description: newDescription || undefined,
      entries: newEntries,
    });
  };

  const handleAddEntry = () => {
    if (!viewingGroup) return;
    const { entry, error } = draftToPayload(detailDraft);
    if (error) {
      setDetailDraftError(error);
      return;
    }
    addEntryMutation.mutate({ groupId: viewingGroup.id, entry });
  };

  return (
    <div className="space-y-4">
      {/* ── Explanation ── */}
      <Card className="border-primary/20 bg-primary/5">
        <CardContent className="p-4">
          <div className="flex items-start gap-3">
            <Server className="h-5 w-5 text-primary mt-0.5 shrink-0" />
            <div>
              <p className="font-semibold text-sm">Recursos</p>
              <p className="text-xs text-on-surface-variant mt-0.5">
                Agrupá destinos para usarlos en las reglas de Firewall. Cada destino puede ser una IP o subred
                completa, o una IP limitada a un puerto o rango TCP/UDP. Ejemplo: «Servidores» con db=192.168.70.4
                y ts=192.168.70.5:5432. Después usá el recurso como destino de una regla grupo → recurso.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* ── Create form ── */}
      {showCreate && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm flex items-center gap-2">
              <Plus className="h-4 w-4" /> Nuevo recurso
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label className="text-xs">Nombre</Label>
                <Input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="Ej: Servidores" />
              </div>
              <div className="space-y-1">
                <Label className="text-xs">Red</Label>
                <Select value={newNetworkId} onValueChange={setNewNetworkId}>
                  <SelectTrigger><SelectValue placeholder="Seleccionar red" /></SelectTrigger>
                  <SelectContent>
                    {networks.map((n: Network) => (
                      <SelectItem key={n.id} value={String(n.id)}>
                        {n.name} ({n.subnet})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-1">
              <Label className="text-xs">Descripción</Label>
              <Input value={newDescription} onChange={(e) => setNewDescription(e.target.value)} placeholder="Opcional" />
            </div>

            <div className="space-y-2">
              <Label className="text-xs">Destinos</Label>
              <EntryDraftForm
                draft={newDraft}
                onChange={setNewDraft}
                onSubmit={handleAddEntryToForm}
                error={newDraftError}
              />
              {newEntries.length > 0 && (
                <div className="space-y-1 mt-2">
                  {newEntries.map((e, i) => (
                    <div key={`${e.ip_address}-${e.port_start ?? "all"}-${i}`} className="flex items-center gap-2 text-sm bg-surface-2/30 rounded-md px-3 py-1.5">
                      <Server className="h-3 w-3 text-on-surface-variant" />
                      <code className="font-mono text-xs">{e.ip_address}</code>
                      {e.port_start != null && (
                        <Badge variant="outline" className="text-xs py-0 font-mono">
                          {e.protocol}/{e.port_start === e.port_end ? e.port_start : `${e.port_start}-${e.port_end}`}
                        </Badge>
                      )}
                      {e.port_start == null && <span className="text-[11px] text-on-surface-variant">todos los puertos</span>}
                      {e.label && <Badge variant="secondary" className="text-xs py-0">{e.label}</Badge>}
                      <button onClick={() => setNewEntries((prev) => prev.filter((_, j) => j !== i))} className="ml-auto text-on-surface-variant hover:text-danger">
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {createMutation.isError && (
              <p className="text-xs text-danger" role="alert">{errorText(createMutation.error)}</p>
            )}

            <div className="flex gap-2 justify-end">
              <Button variant="outline" size="sm" onClick={() => { setShowCreate(false); resetCreateForm(); }}>
                Cancelar
              </Button>
              <Button size="sm" onClick={handleCreate} disabled={createMutation.isPending || !newName || !newNetworkId}>
                Crear
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ── Resources list ── */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between py-3">
          <div>
            <CardTitle className="text-sm flex items-center gap-2">
              <MapPin className="h-4 w-4" /> Recursos
            </CardTitle>
            <CardDescription className="text-xs mt-0.5">
              {ipGroups.length} recurso{ipGroups.length !== 1 ? "s" : ""} definido{ipGroups.length !== 1 ? "s" : ""}
            </CardDescription>
          </div>
          <Button size="sm" variant="outline" onClick={() => setShowCreate(true)}>
            <Plus className="h-4 w-4 mr-1" /> Nuevo recurso
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">Cargando...</p>
          ) : ipGroups.length === 0 ? (
            <p className="px-6 py-8 text-center text-sm text-on-surface-variant">
              Sin recursos todavía. Creá uno para empezar.
            </p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-surface-2/40">
                  <th className="text-left px-4 py-2 font-medium">Nombre</th>
                  <th className="text-left px-4 py-2 font-medium">Red</th>
                  <th className="text-left px-4 py-2 font-medium">Destinos</th>
                  <th className="text-left px-4 py-2 font-medium">Descripción</th>
                  <th className="text-right px-4 py-2 font-medium">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {ipGroups.map((g: IpGroup) => (
                  <tr key={g.id} className="border-b last:border-0 hover:bg-surface-2/10 transition-colors">
                    <td className="px-4 py-2 font-medium">
                      <button
                        className="text-left hover:text-primary transition-colors"
                        onClick={() => setViewingGroup(g)}
                      >
                        {g.name}
                      </button>
                    </td>
                    <td className="px-4 py-2">
                      <span className="text-on-surface-variant text-xs">{g.network_name}</span>
                      <code className="text-xs ml-1 font-mono">{g.subnet}</code>
                    </td>
                    <td className="px-4 py-2">
                      <Badge variant="secondary" className="text-xs">{g.entry_count}</Badge>
                    </td>
                    <td className="px-4 py-2 text-xs text-on-surface-variant max-w-[200px] truncate">
                      {g.description || "—"}
                    </td>
                    <td className="px-4 py-2 text-right">
                      <div className="flex items-center justify-end gap-1">
                        <Button variant="ghost" size="icon" onClick={() => setViewingGroup(g)}>
                          <Edit className="h-4 w-4" />
                        </Button>
                        <Button variant="ghost" size="icon" onClick={() => setDeleteConfirm(g)}>
                          <Trash2 className="h-4 w-4 text-danger" />
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>

      {/* ── Resource detail dialog ── */}
      <Dialog open={!!viewingGroup} onOpenChange={(open) => {
        if (!open) {
          setViewingGroup(null);
          setDetailDraft(EMPTY_DRAFT);
          setDetailDraftError("");
        }
      }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <MapPin className="h-4 w-4" />
              {viewingGroup?.name}
            </DialogTitle>
            <DialogDescription>
              {viewingGroup?.network_name} ({viewingGroup?.subnet})
              {viewingGroup?.description && ` — ${viewingGroup.description}`}
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            <EntryDraftForm
              draft={detailDraft}
              onChange={setDetailDraft}
              onSubmit={handleAddEntry}
              error={detailDraftError || (addEntryMutation.isError ? errorText(addEntryMutation.error) : "")}
              disabled={addEntryMutation.isPending}
            />

            {viewingGroup?.entries.length === 0 && (
              <p className="text-xs text-on-surface-variant text-center py-2">Sin destinos cargados</p>
            )}

            <div className="space-y-1">
              {viewingGroup?.entries.map((e: IpGroupEntry) => (
                <EntryRow
                  key={e.id}
                  entry={e}
                  deleting={deleteEntryMutation.isPending}
                  onDelete={() => setEntryToDelete({ groupId: viewingGroup.id, entry: e })}
                />
              ))}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={entryToDelete !== null}
        danger
        busy={deleteEntryMutation.isPending}
        title={`¿Quitar ${entryToDelete?.entry.ip_address ?? ""}${entryToDelete?.entry.port_label ? ` (${entryToDelete.entry.port_label})` : ""}?`}
        body="Las reglas que usan este recurso dejan de permitir o bloquear este destino en cuanto se aplique el cambio."
        action="Quitar destino"
        onCancel={() => setEntryToDelete(null)}
        onConfirm={() => {
          if (!entryToDelete) return;
          deleteEntryMutation.mutate(
            { groupId: entryToDelete.groupId, entryId: entryToDelete.entry.id },
            { onSettled: () => setEntryToDelete(null) },
          );
        }}
      />

      {/* ── Delete confirmation ── */}
      <Dialog open={!!deleteConfirm} onOpenChange={(open) => !open && setDeleteConfirm(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Eliminar recurso</DialogTitle>
            <DialogDescription>
              ¿Estás seguro de eliminar "{deleteConfirm?.name}"? Esta acción no se puede deshacer.
              Si hay reglas que usan este recurso, deberás eliminarlas primero.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteConfirm(null)}>Cancelar</Button>
            <Button variant="destructive" onClick={() => deleteConfirm && deleteMutation.mutate(deleteConfirm.id)}>
              Eliminar
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
