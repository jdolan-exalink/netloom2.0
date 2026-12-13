import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { QueryState } from "@/components/ui/page-state";
import { isAxiosError } from "axios";
import { CheckCircle2, Plus, Search, Shield } from "lucide-react";
import { Link } from "react-router-dom";
import { Trans, useTranslation } from "react-i18next";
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
  name: z.string().min(1, "sites.form.nameRequired"),
  subnet: z.string().regex(/^\d+\.\d+\.\d+\.\d+\/\d+$/, "sites.form.subnetFormat"),
  description: z.string().optional(),
  network_type: z.enum(["lan", "vpn"]).default("lan"),
  is_default: z.boolean().default(false),
  nat_enabled: z.boolean().default(true),
  peer_id: z.number().nullable().optional(),
  gateway_ip: z.string().optional(),
});
type FormData = z.infer<typeof schema>;

const FILTERS: Array<{ key: NetworkFilter; labelKey?: string; label?: string }> = [
  { key: "all", labelKey: "sites.filters.all" },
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
  const { t } = useTranslation();
  const qc = useQueryClient();
  // `?q=` comes from the Ctrl K palette.
  const [search, setSearch] = useState(() => new URLSearchParams(window.location.search).get("q") ?? "");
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
          <span className="sr-only">{t("sites.search")}</span>
          <Search className="pointer-events-none absolute left-4 size-4 text-muted-fg" aria-hidden />
          <input
            type="search"
            aria-label={t("sites.search")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("sites.searchPlaceholder")}
            className="min-h-11 w-full rounded-full border border-outline-variant bg-surface-dim pr-4 pl-10 text-sm text-on-surface placeholder:text-muted-fg focus:border-primary focus:outline-none"
          />
        </label>
        <div role="group" aria-label={t("sites.filters.label")} className="flex flex-wrap gap-2">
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
                {f.labelKey ? t(f.labelKey) : f.label}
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
            {t("sites.viewRoutes")}
          </Link>
          <Button
            variant="outline"
            onClick={() => applyChanges.mutate()}
            disabled={applyChanges.isPending}
            className="rounded-full"
          >
            {applyChanges.isPending ? (
              t("sites.applying")
            ) : (
              <span className="flex items-center gap-2"><CheckCircle2 className="h-4 w-4" aria-hidden />{t("sites.applyChanges")}</span>
            )}
          </Button>
          <button
            type="button"
            onClick={() => setShowCreateDialog(true)}
            className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary"
          >
            <Plus className="size-4" aria-hidden />
            {t("sites.newNetwork")}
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
              {networks.length === 0 ? t("sites.empty") : t("sites.noMatch")}
            </p>
            {networks.length === 0 && (
              <p className="text-xs text-on-surface-variant/70">
                {t("sites.emptyHint")}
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
            <DialogTitle>{t("sites.newNetwork")}</DialogTitle>
            <DialogDescription>
              {t("sites.create.description")}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={createForm.handleSubmit((d) => create.mutate(d))} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="net-name">{t("sites.create.name")}</Label>
              <Input id="net-name" placeholder={t("sites.create.namePlaceholder")} {...createForm.register("name")} />
              {createForm.formState.errors.name && (
                <p className="text-xs text-danger">{t(createForm.formState.errors.name.message ?? "")}</p>
              )}
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-subnet">{t("sites.create.subnet")}</Label>
              <Input id="net-subnet" placeholder="192.168.1.0/24" className="font-mono" {...createForm.register("subnet")} />
              {createForm.formState.errors.subnet && (
                <p className="text-xs text-danger">{t(createForm.formState.errors.subnet.message ?? "")}</p>
              )}
            </div>
            <div className="space-y-1">
              <Label>{t("sites.create.type")}</Label>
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
              <Label htmlFor="net-desc">{t("sites.create.description2")}</Label>
              <Input id="net-desc" placeholder={t("sites.create.optional")} {...createForm.register("description")} />
            </div>

            <div className="col-span-1 flex items-center gap-3 py-1 sm:col-span-2">
              <Switch
                id="nat_enabled"
                checked={createForm.watch("nat_enabled") ?? true}
                onCheckedChange={(v) => createForm.setValue("nat_enabled", v)}
              />
              <div>
                <Label htmlFor="nat_enabled" className="cursor-pointer">{t("sites.create.natEnabled")}</Label>
                <p className="text-xs text-on-surface-variant">
                  {t("sites.create.natHint")}
                </p>
              </div>
            </div>

            <div className="space-y-1">
              <Label>{t("sites.create.gateway")}</Label>
              <Select
                value={createForm.watch("peer_id")?.toString() ?? "none"}
                onValueChange={(v) => {
                  createForm.setValue("peer_id", v === "none" ? null : Number(v));
                  if (v !== "none") createForm.setValue("gateway_ip", "");
                }}
              >
                <SelectTrigger><SelectValue placeholder={t("sites.create.gatewayNone")} /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">{t("sites.create.gatewayNone")}</SelectItem>
                  {allPeers.filter((p) => p.peer_type === "branch_office" || p.is_system).map((p) => (
                    <SelectItem key={p.id} value={String(p.id)}>{p.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="net-gateway-ip">{t("sites.create.nextHop")}</Label>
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
                <Trans i18nKey="sites.create.firewallNote" components={{ b: <strong /> }} />
              </span>
            </p>

            {create.error && (
              <p className="col-span-1 text-sm text-danger sm:col-span-2" role="alert">{errorText(create.error)}</p>
            )}

            <div className="col-span-1 flex justify-end gap-2 sm:col-span-2">
              <Button type="button" variant="outline" onClick={() => setShowCreateDialog(false)}>
                {t("common.cancel")}
              </Button>
              <Button type="submit" disabled={create.isPending}>
                {create.isPending ? t("sites.create.creating") : t("sites.create.submit")}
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
            <DialogTitle>{t("sites.addPeer.title")}</DialogTitle>
            <DialogDescription>
              {selectedForAdd ? t("sites.addPeer.descriptionNamed", { name: selectedForAdd.name }) : t("sites.addPeer.descriptionGeneric")}
            </DialogDescription>
          </DialogHeader>
          <div className="py-2">
            <Select value={selectedPeerId?.toString() ?? ""} onValueChange={(v) => setSelectedPeerId(parseInt(v))}>
              <SelectTrigger>
                <SelectValue placeholder={t("sites.addPeer.placeholder")} />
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
                  <p className="px-3 py-2 text-sm text-on-surface-variant">{t("sites.addPeer.noneAvailable")}</p>
                )}
              </SelectContent>
            </Select>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setAddPeerNetworkId(null); setSelectedPeerId(null); }}>
              {t("common.cancel")}
            </Button>
            <Button
              onClick={() => addPeerNetworkId && selectedPeerId && addPeer.mutate({ networkId: addPeerNetworkId, peerId: selectedPeerId })}
              disabled={!selectedPeerId || addPeer.isPending}
            >
              {addPeer.isPending ? t("sites.addPeer.adding") : t("sites.addPeer.submit")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ── Delete ─────────────────────────────────────────────────────────── */}
      <ConfirmDialog
        open={!!deleteNetwork}
        danger
        busy={remove.isPending}
        title={t("sites.delete.title", { name: deleteNetwork?.name ?? "" })}
        body={t("sites.delete.body")}
        action={t("sites.delete.action")}
        onConfirm={() => deleteNetwork && remove.mutate(deleteNetwork.id)}
        onCancel={() => setDeleteNetwork(null)}
      />
    </div>
  );
}
