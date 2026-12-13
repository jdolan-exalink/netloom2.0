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
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import type { Network, PeerGroup } from "@/types/network";
import { ConfirmDialog } from "@/pages/devices/ConfirmDialog";
import { GroupDetail, type GroupDetailAction, type GroupDetailTab } from "./GroupDetail";
import { GroupsStats, type GroupFilter } from "./GroupsStats";
import { GroupsTable, type GroupRowAction } from "./GroupsTable";

const schema = z.object({
  name: z.string().min(1, "groupsPage.createDialog.nameRequired"),
  description: z.string().optional(),
});
type FormData = z.infer<typeof schema>;

const FILTERS: Array<{ key: GroupFilter; labelKey: string }> = [
  { key: "all", labelKey: "groupsPage.filters.all" },
  { key: "with", labelKey: "groupsPage.filters.with" },
  { key: "empty", labelKey: "groupsPage.filters.empty" },
];

export function GroupsPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  // `?q=` comes from the Ctrl K palette.
  const [search, setSearch] = useState(() => new URLSearchParams(window.location.search).get("q") ?? "");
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
    onError: (err: unknown) => setAssignNetworkError(detailOf(err, t("groupsPage.assignNetwork.error"))),
  });

  const createNetwork = useMutation({
    mutationFn: (data: { name: string; subnet: string; description?: string; peer_id?: number }) =>
      networksApi.create(data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["networks"] });
      setAddNetworkGroupId(null);
      setNetName(""); setNetSubnet(""); setNetDesc(""); setNetPeerId(""); setNetError("");
    },
    onError: (err: unknown) => setNetError(detailOf(err, t("groupsPage.addNetwork.error"))),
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
    if (!netName.trim()) { setNetError(t("groupsPage.addNetwork.nameRequired")); return; }
    if (!/^\d+\.\d+\.\d+\.\d+\/\d+$/.test(netSubnet.trim())) { setNetError(t("groupsPage.addNetwork.subnetInvalid")); return; }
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
          <span className="sr-only">{t("groupsPage.search")}</span>
          <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
          <input
            type="search"
            aria-label={t("groupsPage.search")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("groupsPage.searchPlaceholder")}
            className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
          />
        </label>
        <div role="group" aria-label={t("groupsPage.filters.label")} className="flex flex-wrap gap-2">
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
                {t(f.labelKey)}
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
          {t("groupsPage.create")}
        </button>
      </div>

      {/* ── List ───────────────────────────────────────────────────────────── */}
      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        <QueryState query={groupsQuery}>
        {shown.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
            <p className="text-sm text-on-surface-variant">
              {groups.length === 0 ? t("groupsPage.emptyNone") : t("groupsPage.emptyNoMatch")}
            </p>
            {groups.length === 0 && (
              <p className="text-xs text-on-surface-variant/70">{t("groupsPage.emptyHint")}</p>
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
            <DialogTitle>{t("groupsPage.create")}</DialogTitle>
            <DialogDescription>
              {t("groupsPage.createDialog.description")}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSubmit((d) => create.mutate(d))} className="space-y-4">
            <div>
              <Label htmlFor="group-name">{t("groupsPage.createDialog.name")}</Label>
              <Input id="group-name" placeholder="soporte" {...register("name")} className="mt-1" />
              {errors.name && <p className="mt-1 text-xs text-danger">{t(errors.name.message ?? "")}</p>}
            </div>
            <div>
              <Label htmlFor="group-description">{t("groupsPage.createDialog.descriptionLabel")}</Label>
              <Input id="group-description" placeholder={t("groupsPage.createDialog.optional")} {...register("description")} className="mt-1" />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setShowCreateDialog(false)}>
                {t("common.cancel")}
              </Button>
              <Button type="submit" disabled={isSubmitting || create.isPending}>
                {(isSubmitting || create.isPending) && <Loader2 className="h-4 w-4 mr-2 animate-spin" aria-hidden />}
                {t("groupsPage.create")}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* ── Add peers ──────────────────────────────────────────────────────── */}
      <Dialog open={addPeersGroupId !== null} onOpenChange={(open) => { if (!open) { setAddPeersGroupId(null); setSelectedPeerIds(new Set()); } }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("groupsPage.addPeers.title")}</DialogTitle>
            <DialogDescription>{t("groupsPage.addPeers.description")}</DialogDescription>
          </DialogHeader>
          <div className="max-h-72 space-y-1 overflow-y-auto py-2">
            {availablePeers.length === 0 ? (
              <p className="py-2 text-sm text-on-surface-variant">{t("groupsPage.addPeers.none")}</p>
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
              {t("common.cancel")}
            </Button>
            <Button
              disabled={selectedPeerIds.size === 0 || addMember.isPending}
              onClick={() => {
                if (addPeersGroupId) addMember.mutate({ groupId: addPeersGroupId, peerIds: [...selectedPeerIds] });
              }}
            >
              {addMember.isPending ? t("groupsPage.addPeers.adding") : t("groupsPage.addPeers.submit", { n: selectedPeerIds.size || "" })}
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
            <DialogTitle>{t("groupsPage.addNetwork.title")}</DialogTitle>
            <DialogDescription>
              {t("groupsPage.addNetwork.description")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1">
              <Label htmlFor="net-name">{t("groupsPage.addNetwork.name")}</Label>
              <Input id="net-name" placeholder={t("groupsPage.addNetwork.namePlaceholder")} value={netName} onChange={(e) => setNetName(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-subnet">{t("groupsPage.addNetwork.subnet")}</Label>
              <Input id="net-subnet" placeholder={t("groupsPage.addNetwork.subnetPlaceholder")} value={netSubnet} onChange={(e) => setNetSubnet(e.target.value)} className="font-mono" />
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-desc">{t("groupsPage.createDialog.descriptionLabel")}</Label>
              <Input id="net-desc" placeholder={t("groupsPage.createDialog.optional")} value={netDesc} onChange={(e) => setNetDesc(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>{t("groupsPage.addNetwork.gateway")}</Label>
              <Select value={netPeerId} onValueChange={setNetPeerId}>
                <SelectTrigger>
                  <SelectValue placeholder={t("groupsPage.addNetwork.gatewayNone")} />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none__">{t("groupsPage.addNetwork.gatewayNoneOption")}</SelectItem>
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
                {t("groupsPage.addNetwork.gatewayHint")}
              </p>
            </div>
            {netError && <p className="text-xs text-danger">{netError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAddNetworkGroupId(null)}>{t("common.cancel")}</Button>
            <Button onClick={handleCreateNetwork} disabled={createNetwork.isPending}>
              {createNetwork.isPending ? t("groupsPage.addNetwork.creating") : t("groupsPage.addNetwork.submit")}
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
            <DialogTitle>{t("groupsPage.assignNetwork.title")}</DialogTitle>
            <DialogDescription>
              {t("groupsPage.assignNetwork.description")}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div className="space-y-1">
              <Label>{t("groupsPage.assignNetwork.network")}</Label>
              <Select value={assignNetworkId} onValueChange={setAssignNetworkId}>
                <SelectTrigger>
                  <SelectValue placeholder={t("groupsPage.assignNetwork.networkPlaceholder")} />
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
              <Label>{t("groupsPage.assignNetwork.action")}</Label>
              <Select value={assignNetworkAction} onValueChange={(v) => setAssignNetworkAction(v as "allow" | "deny")}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="allow">{t("groupsPage.assignNetwork.allow")}</SelectItem>
                  <SelectItem value="deny">{t("groupsPage.assignNetwork.deny")}</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {assignNetworkError && <p className="text-xs text-danger">{assignNetworkError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAssignNetworkGroupId(null)}>{t("common.cancel")}</Button>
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
              {assignNetworkToGroup.isPending ? t("groupsPage.assignNetwork.assigning") : t("groupsPage.assignNetwork.submit")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Delete group ───────────────────────────────────────────────────── */}
      <ConfirmDialog
        open={!!deleteGroup}
        danger
        busy={del.isPending}
        title={t("groupsPage.deleteDialog.title", { name: deleteGroup?.name ?? "" })}
        body={t("groupsPage.deleteDialog.body")}
        action={t("groupsPage.deleteDialog.action")}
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
