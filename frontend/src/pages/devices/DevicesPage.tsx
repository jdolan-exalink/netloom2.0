import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Plus, QrCode, Server, User } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { groupsApi } from "@/api/networks";
import { peersApi } from "@/api/peers";
import { dashboardApi } from "@/api/dashboard";
import { syncApi } from "@/api/sync";
import { errorText } from "@/pages/sync/errors";
import { EmptyState, ErrorState, LoadingRows } from "@/components/ui/page-state";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { Peer } from "@/types/peer";
import { ConfirmDialog } from "./ConfirmDialog";
import { DeviceDetail } from "./DeviceDetail";
import { EnrollDialog } from "./EnrollDialog";
import { QrEnrollDialog } from "./QrEnrollDialog";
import { DeviceFilters, filterDevices, listableDevices, type DeviceFilter } from "./DeviceFilters";
import { DeviceStats } from "./DeviceStats";
import { DeviceTable, type RowAction } from "./DeviceTable";
import { BranchOfficeWizard, ConfigSyncDialog, RoadWarriorWizard } from "./legacyDialogs";
import { ConfigDialog } from "./ConfigDialog";
import { EditPeerDialog } from "./EditPeerDialog";
import { ResetPasswordDialog } from "./ResetPasswordDialog";
import { StatusDialog } from "./StatusDialog";

type DeviceDialog = "config" | "edit" | "status" | "resetPassword" | "sync" | null;
type ConfirmKind = "delete" | "regen" | "disable" | "reject";
const PAGE_SIZE = 50;

/** A clock for "hace 3 min" labels. Stops while the tab is hidden and catches up when it shows again. */
function useNow(intervalMs = 15_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    let id: ReturnType<typeof setInterval> | undefined;
    const start = () => {
      setNow(Date.now());
      id = setInterval(() => setNow(Date.now()), intervalMs);
    };
    const stop = () => clearInterval(id);
    const onVisibility = () => (document.hidden ? stop() : start());
    if (!document.hidden) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [intervalMs]);
  return now;
}

export function DevicesPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const now = useNow();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<DeviceFilter>("all");
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { id: routeId } = useParams();
  // The open device lives in the URL (/peers/12): it can be shared and Back closes it.
  // `?id=` is the older link from the map; it still works.
  const selectedId = (() => {
    const id = Number(routeId ?? params.get("id"));
    return Number.isInteger(id) && id > 0 ? id : null;
  })();
  const setSelectedId = (id: number | null) => navigate(id === null ? "/peers" : `/peers/${id}`);
  const [dialog, setDialog] = useState<DeviceDialog>(null);
  const [dialogPeer, setDialogPeer] = useState<Peer | null>(null);
  const [actionError, setActionError] = useState("");
  const [confirm, setConfirm] = useState<{ peer: Peer; kind: ConfirmKind } | null>(null);
  const [wizard, setWizard] = useState<"roadwarrior" | "branch_office" | null>(null);
  const [enrollOpen, setEnrollOpen] = useState(false);
  const [qrOpen, setQrOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);

  const peersQuery = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const peers = peersQuery.data ?? [];
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  // Public endpoint + traffic per device, for the "Red" column.
  const { data: peersStatus = [] } = useQuery({
    queryKey: ["peers-status"],
    queryFn: () => dashboardApi.peersStatus().then((r) => r.data),
    refetchInterval: 15_000,
  });

  // Connection channel (WireGuard / NetLoom / MikroTik / OPNsense) and route drift.
  const { data: syncOverview } = useQuery({
    queryKey: ["sync-overview"],
    queryFn: () => syncApi.overview().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const syncItems = syncOverview?.items ?? [];

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["peers"] });
    qc.invalidateQueries({ queryKey: ["topology"] });
  };

  const toggle = useMutation({ mutationFn: (id: number) => peersApi.toggle(id), onSuccess: refresh });
  const approve = useMutation({
    mutationFn: (id: number) => peersApi.approve(id),
    onSuccess: refresh,
    onError: (err: unknown) => setActionError(errorText(err)),
  });
  const reject = useMutation({
    mutationFn: (id: number) => peersApi.reject(id),
    onSuccess: (res, id) => {
      setConfirm(null);
      refresh();
      if ("deleted" in res.data && selectedId === id) setSelectedId(null); // a rejected new device is gone
    },
    onError: (err: unknown) => setActionError(errorText(err)),
  });
  const regen = useMutation({
    mutationFn: (id: number) => peersApi.regenerateKeys(id),
    onSuccess: () => {
      setConfirm(null);
      refresh();
    },
  });
  const revoke = useMutation({
    mutationFn: (id: number) => peersApi.revoke(id),
    onSuccess: () => {
      setConfirm(null);
      refresh();
      setSelectedId(null);
      setDialog(null);
      setDialogPeer(null);
    },
  });

  const shown = filterDevices(peers, query, filter, now);
  const all = listableDevices(peers);

  // Pagination: 50 rows per page; back to page 1 when the filter changes.
  const pages = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [query, filter]);
  const current = Math.min(page, pages);
  const pageRows = shown.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE);

  // Bulk selection: ids of devices that still exist.
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const onCheck = (ids: number[], on: boolean) =>
    setChecked((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
      return next;
    });
  const picked = peers.filter((p) => checked.has(p.id));
  const [bulk, setBulk] = useState<"enable" | "disable" | "delete" | null>(null);
  const runBulk = useMutation({
    mutationFn: async (kind: "enable" | "disable" | "delete") => {
      const targets = picked.filter((p) => (kind === "enable" ? !p.is_enabled : kind === "disable" ? p.is_enabled : true));
      const results = await Promise.allSettled(
        targets.map((p) => (kind === "delete" ? peersApi.revoke(p.id) : peersApi.toggle(p.id))),
      );
      const failed = results.filter((r) => r.status === "rejected").length;
      if (failed) throw new Error(t("devices.bulk.failed", { count: failed }));
    },
    onSettled: (_d, err) => {
      setBulk(null);
      setChecked(new Set());
      setActionError(err ? errorText(err) : "");
      refresh();
    },
  });
  const selected = peers.find((p) => p.id === selectedId) ?? null;
  const closeWizard = () => {
    setWizard(null);
    refresh();
    qc.invalidateQueries({ queryKey: ["users"] });
  };

  /** One entry point for the table rows and the detail tabs. */
  const handleAction = (peer: Peer, action: RowAction) => {
    setActionError("");
    switch (action) {
      case "config":
        // One popup for every delivery method: QR, .conf and the router commands.
        setDialogPeer(peer);
        setDialog("config");
        return;
      case "edit":
      case "status":
      case "resetPassword":
      case "sync":
        setDialogPeer(peer);
        setDialog(action);
        return;
      case "syncRouter": {
        const routerId = syncItems.find((i) => i.peer_id === peer.id)?.router?.id;
        if (!routerId) return;
        void syncApi
          .sync(routerId)
          .then(() => {
            qc.invalidateQueries({ queryKey: ["sync-overview"] });
            qc.invalidateQueries({ queryKey: ["peers"] });
            qc.invalidateQueries({ queryKey: ["topology"] });
          })
          .catch((err: unknown) => setActionError(errorText(err)));
        return;
      }
      case "toggle":
        // Switching a device off cuts its tunnel: ask first. Switching it on is harmless.
        if (peer.is_enabled) setConfirm({ peer, kind: "disable" });
        else toggle.mutate(peer.id);
        return;
      case "approve":
        approve.mutate(peer.id);
        return;
      case "reject":
        setConfirm({ peer, kind: "reject" });
        return;
      case "regen":
        setConfirm({ peer, kind: "regen" });
        return;
      case "delete":
        setConfirm({ peer, kind: "delete" });
        return;
    }
  };

  if (wizard) {
    return (
      <div className="mx-auto max-w-3xl">
        {wizard === "roadwarrior" ? (
          <RoadWarriorWizard onDone={closeWizard} onCancel={() => setWizard(null)} />
        ) : (
          <BranchOfficeWizard onDone={closeWizard} onCancel={() => setWizard(null)} />
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("devices.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("devices.subtitle")}</p>
        </div>
        <div className="relative">
          <button
            type="button"
            aria-expanded={addOpen}
            onClick={() => setAddOpen((v) => !v)}
            className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary"
          >
            <Plus className="size-4" aria-hidden />
            {t("devices.add")}
          </button>
          {addOpen && (
            <>
              <button
                type="button"
                aria-label={t("devices.addClose")}
                className="fixed inset-0 z-20 cursor-default"
                onClick={() => setAddOpen(false)}
              />
              <div className="absolute right-0 z-30 mt-2 w-72 rounded-m3-lg border border-outline-variant bg-surface-1 p-2 shadow-2xl">
                {(["roadwarrior", "branch_office"] as const).map((w) => (
                  <button
                    key={w}
                    type="button"
                    onClick={() => {
                      setAddOpen(false);
                      setWizard(w);
                    }}
                    className="flex min-h-14 w-full items-start gap-3 rounded-m3-md px-3 py-2.5 text-left hover:bg-surface-2"
                  >
                    <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-m3-sm bg-primary/15 text-primary">
                      {w === "roadwarrior" ? <User className="size-4" aria-hidden /> : <Building2 className="size-4" aria-hidden />}
                    </span>
                    <span className="min-w-0">
                      <span className="block text-sm font-bold text-on-surface">
                        {w === "roadwarrior" ? t("devices.addUser") : t("devices.addSite")}
                      </span>
                      <span className="block text-xs text-on-surface-variant">
                        {w === "roadwarrior" ? t("devices.addUserHint") : t("devices.addSiteHint")}
                      </span>
                    </span>
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    setAddOpen(false);
                    setEnrollOpen(true);
                  }}
                  className="flex min-h-14 w-full items-start gap-3 rounded-m3-md px-3 py-2.5 text-left hover:bg-surface-2"
                >
                  <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-m3-sm bg-primary/15 text-primary">
                    <Server className="size-4" aria-hidden />
                  </span>
                  <span className="min-w-0">
                    <span className="block text-sm font-bold text-on-surface">{t("devices.addMachine")}</span>
                    <span className="block text-xs text-on-surface-variant">{t("devices.addMachineHint")}</span>
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setAddOpen(false);
                    setQrOpen(true);
                  }}
                  className="flex min-h-14 w-full items-start gap-3 rounded-m3-md px-3 py-2.5 text-left hover:bg-surface-2"
                >
                  <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-m3-sm bg-primary/15 text-primary">
                    <QrCode className="size-4" aria-hidden />
                  </span>
                  <span className="min-w-0">
                    <span className="block text-sm font-bold text-on-surface">{t("devices.addQr")}</span>
                    <span className="block text-xs text-on-surface-variant">{t("devices.addQrHint")}</span>
                  </span>
                </button>
              </div>
            </>
          )}
        </div>
      </header>

      <DeviceStats peers={peers} filter={filter} onFilter={setFilter} now={now} />

      <DeviceFilters peers={peers} query={query} onQuery={setQuery} filter={filter} onFilter={setFilter} now={now} />

      {actionError && (
        <p role="alert" className="rounded-m3-md border border-danger/30 bg-danger/5 px-4 py-3 text-sm text-danger">
          {actionError}
        </p>
      )}

      <section className="min-w-0 overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
        {peersQuery.isLoading ? (
          <LoadingRows rows={6} />
        ) : peersQuery.isError ? (
          <ErrorState message={errorText(peersQuery.error)} onRetry={() => void peersQuery.refetch()} />
        ) : shown.length === 0 ? (
          <EmptyState message={all.length === 0 ? t("devices.emptyAll") : t("devices.empty")} />
        ) : (
          <DeviceTable
            peers={pageRows}
            checked={checked}
            onCheck={onCheck}
            groups={groups}
            statuses={peersStatus}
            syncItems={syncItems}
            selectedId={selectedId}
            onSelect={setSelectedId}
            onAction={handleAction}
            now={now}
          />
        )}
        {pages > 1 && (
          <nav aria-label={t("devices.pager.label")} className="flex items-center justify-between gap-3 border-t border-outline-variant px-5 py-3 text-sm">
            <span className="text-on-surface-variant">
              {t("devices.pager.range", {
                from: (current - 1) * PAGE_SIZE + 1,
                to: Math.min(current * PAGE_SIZE, shown.length),
                total: shown.length,
              })}
            </span>
            <span className="flex gap-2">
              <button type="button" disabled={current === 1} onClick={() => setPage(current - 1)} className="min-h-11 rounded-full border border-outline px-4 font-semibold text-on-surface disabled:opacity-40">
                {t("devices.pager.prev")}
              </button>
              <button type="button" disabled={current === pages} onClick={() => setPage(current + 1)} className="min-h-11 rounded-full border border-outline px-4 font-semibold text-on-surface disabled:opacity-40">
                {t("devices.pager.next")}
              </button>
            </span>
          </nav>
        )}
      </section>

      {picked.length > 0 && (
        <div
          role="region"
          aria-label={t("devices.bulk.label")}
          className="sticky bottom-4 z-20 mx-auto flex flex-wrap items-center gap-2 rounded-full border border-outline-variant bg-surface-1 px-4 py-2 shadow-2xl"
        >
          <span className="px-2 text-sm font-bold text-on-surface">{t("devices.bulk.count", { count: picked.length })}</span>
          <button type="button" onClick={() => runBulk.mutate("enable")} disabled={runBulk.isPending} className="min-h-11 rounded-full border border-outline px-4 text-sm font-semibold text-on-surface hover:bg-surface-2">
            {t("devices.bulk.enable")}
          </button>
          <button type="button" onClick={() => setBulk("disable")} className="min-h-11 rounded-full border border-outline px-4 text-sm font-semibold text-on-surface hover:bg-surface-2">
            {t("devices.bulk.disable")}
          </button>
          <button type="button" onClick={() => setBulk("delete")} className="min-h-11 rounded-full border border-danger/50 px-4 text-sm font-semibold text-danger hover:bg-danger/10">
            {t("devices.bulk.delete")}
          </button>
          <button type="button" onClick={() => setChecked(new Set())} className="min-h-11 rounded-full px-4 text-sm font-semibold text-on-surface-variant hover:bg-surface-2">
            {t("devices.bulk.clear")}
          </button>
        </div>
      )}

      {bulk && (
        <ConfirmDialog
          open
          danger
          busy={runBulk.isPending}
          title={t(`devices.bulk.${bulk}Title`, { count: picked.length })}
          body={t(`devices.bulk.${bulk}Body`)}
          action={t(`devices.bulk.${bulk}`)}
          onCancel={() => setBulk(null)}
          onConfirm={() => runBulk.mutate(bulk)}
        >
          <ul className="max-h-40 overflow-y-auto rounded-m3-md bg-surface-2 px-4 py-2 text-xs text-on-surface-variant">
            {picked.map((p) => (
              <li key={p.id}>{p.name}</li>
            ))}
          </ul>
        </ConfirmDialog>
      )}

      {selected && (
        <Dialog open onOpenChange={(v) => { if (!v) setSelectedId(null); }}>
          <DialogContent className="max-h-[90dvh] max-w-3xl overflow-y-auto" aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle className="sr-only">{selected.name}</DialogTitle>
            </DialogHeader>
            <DeviceDetail embedded peer={selected} groups={groups} now={now} onAction={handleAction} />
          </DialogContent>
        </Dialog>
      )}

      {dialogPeer && dialog === "config" && (
        <ConfigDialog peer={dialogPeer} open onOpenChange={(v) => { if (!v) { setDialog(null); setDialogPeer(null); } }} />
      )}
      {dialogPeer && dialog === "sync" && (
        <ConfigSyncDialog peer={dialogPeer} close={() => { setDialog(null); setDialogPeer(null); }} />
      )}
      {dialogPeer && dialog === "edit" && (
        <EditPeerDialog
          peer={dialogPeer}
          open
          onOpenChange={(v) => {
            if (!v) {
              setDialog(null);
              setDialogPeer(null);
            }
          }}
        />
      )}
      {dialogPeer && dialog === "status" && (
        <StatusDialog
          peer={dialogPeer}
          status={peersStatus.find((s) => s.id === dialogPeer.id)}
          syncItem={syncItems.find((s) => s.peer_id === dialogPeer.id)}
          now={now}
          open
          onOpenChange={(v) => {
            if (!v) {
              setDialog(null);
              setDialogPeer(null);
            }
          }}
        />
      )}
      {dialogPeer && dialog === "resetPassword" && (
        <ResetPasswordDialog
          peer={dialogPeer}
          open
          onOpenChange={(v) => {
            if (!v) {
              setDialog(null);
              setDialogPeer(null);
            }
          }}
        />
      )}

      <EnrollDialog open={enrollOpen} onClose={() => setEnrollOpen(false)} />
      <QrEnrollDialog open={qrOpen} onClose={() => setQrOpen(false)} />

      {confirm && (
        <ConfirmDialog
          open
          danger={confirm.kind !== "regen"}
          busy={{ delete: revoke.isPending, regen: regen.isPending, disable: toggle.isPending, reject: reject.isPending }[confirm.kind]}
          title={t(`devices.confirm.${confirm.kind}Title`, { name: confirm.peer.name })}
          body={t(`devices.confirm.${confirm.kind}Body`)}
          action={t(`devices.confirm.${confirm.kind}Action`)}
          onConfirm={() => {
            const id = confirm.peer.id;
            if (confirm.kind === "delete") revoke.mutate(id);
            else if (confirm.kind === "regen") regen.mutate(id);
            else if (confirm.kind === "reject") reject.mutate(id);
            else toggle.mutate(id, { onSettled: () => setConfirm(null) });
          }}
          onCancel={() => setConfirm(null)}
        >
          {confirm.kind === "regen" && (
            <ul className="flex flex-col gap-2 rounded-m3-md bg-surface-2 px-4 py-3 text-xs text-on-surface-variant">
              {[1, 2, 3].map((n) => (
                <li key={n} className="flex gap-2">
                  <span className="font-mono font-bold text-primary">{n}.</span>
                  <span>{t(`devices.confirm.regenStep${n}`)}</span>
                </li>
              ))}
            </ul>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}
