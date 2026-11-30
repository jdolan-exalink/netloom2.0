import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { groupsApi } from "@/api/networks";
import { peersApi } from "@/api/peers";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { PHONE_QUERY, useMediaQuery } from "@/lib/useMediaQuery";
import { cn } from "@/lib/utils";
import type { Peer } from "@/types/peer";
import { DeviceDetail, type DeviceDialog } from "./DeviceDetail";
import { DeviceFilters, filterDevices, listableDevices, type DeviceFilter } from "./DeviceFilters";
import { DeviceTable } from "./DeviceTable";
import { BranchOfficeWizard, ConfigSyncDialog, EditPeerForm, QrCodeDialog, RoadWarriorWizard } from "./legacyDialogs";

function useNow(intervalMs = 15_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function GroupsDialog({ peer, onClose }: { peer: Peer; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [ids, setIds] = useState<number[]>(peer.group_ids);
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });
  const save = useMutation({
    mutationFn: () => peersApi.updateGroups(peer.id, ids),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["peers"] });
      qc.invalidateQueries({ queryKey: ["topology"] });
      qc.invalidateQueries({ queryKey: ["groups"] });
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("devices.groupsDialog.title", { name: peer.name })}</DialogTitle>
        </DialogHeader>
        {groups.length === 0 ? (
          <p className="text-sm text-on-surface-variant">{t("devices.groupsDialog.none")}</p>
        ) : (
          <div className="flex flex-col gap-1">
            {groups.map((g) => (
              <label key={g.id} className="flex min-h-11 items-center gap-3 rounded-m3-md px-2 hover:bg-surface-2">
                <input
                  type="checkbox"
                  className="size-4 accent-(--md-primary)"
                  checked={ids.includes(g.id)}
                  onChange={(e) => setIds((cur) => (e.target.checked ? [...cur, g.id] : cur.filter((x) => x !== g.id)))}
                />
                <span className="text-sm font-semibold text-on-surface">{g.name}</span>
              </label>
            ))}
          </div>
        )}
        <DialogFooter>
          <button
            type="button"
            onClick={() => save.mutate()}
            disabled={save.isPending}
            className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
          >
            {t("devices.groupsDialog.save")}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function DevicesPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const phone = useMediaQuery(PHONE_QUERY);
  const now = useNow();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<DeviceFilter>("all");
  const [params] = useSearchParams();
  // `?id=` comes from the map's "Ver en Equipos" link.
  const [selectedId, setSelectedId] = useState<number | null>(() => {
    const id = Number(params.get("id"));
    return Number.isInteger(id) && id > 0 ? id : null;
  });
  const [dialog, setDialog] = useState<DeviceDialog>(null);
  const [wizard, setWizard] = useState<"roadwarrior" | "branch_office" | null>(null);
  const [addOpen, setAddOpen] = useState(false);

  const { data: peers = [] } = useQuery({
    queryKey: ["peers"],
    queryFn: () => peersApi.list().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const shown = filterDevices(peers, query, filter, now);
  const all = listableDevices(peers);
  const selected = peers.find((p) => p.id === selectedId) ?? null;
  const closeWizard = () => {
    setWizard(null);
    qc.invalidateQueries({ queryKey: ["peers"] });
      qc.invalidateQueries({ queryKey: ["topology"] });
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

  const detail = selected && (
    <DeviceDetail
      peer={selected}
      groups={groups}
      now={now}
      onClose={phone ? () => setSelectedId(null) : undefined}
      onOpenDialog={setDialog}
      onRemoved={() => setSelectedId(null)}
    />
  );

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
            <div className="absolute right-0 z-30 mt-2 w-60 rounded-m3-lg border border-outline-variant bg-surface-1 p-1.5 shadow-2xl">
              {(["roadwarrior", "branch_office"] as const).map((w) => (
                <button
                  key={w}
                  type="button"
                  onClick={() => {
                    setAddOpen(false);
                    setWizard(w);
                  }}
                  className="flex min-h-11 w-full items-center rounded-m3-md px-3 text-left text-sm font-semibold text-on-surface hover:bg-surface-2"
                >
                  {w === "roadwarrior" ? t("devices.addUser") : t("devices.addSite")}
                </button>
              ))}
            </div>
          )}
        </div>
      </header>

      <DeviceFilters peers={peers} query={query} onQuery={setQuery} filter={filter} onFilter={setFilter} now={now} />

      <div className="flex flex-wrap items-start gap-4">
        {!(phone && selected) && (
          <section className="min-w-0 flex-[999_1_560px] overflow-hidden rounded-m3-xl border border-outline-variant bg-surface-1">
            {shown.length === 0 ? (
              <p className="px-6 py-12 text-center text-sm text-on-surface-variant">
                {all.length === 0 ? t("devices.emptyAll") : t("devices.empty")}
              </p>
            ) : (
              <DeviceTable peers={shown} groups={groups} selectedId={selectedId} onSelect={setSelectedId} now={now} />
            )}
          </section>
        )}
        {detail && <div className={cn("min-w-0", phone ? "w-full" : "flex-[1_1_320px] lg:max-w-[400px]")}>{detail}</div>}
      </div>

      {selected && dialog === "qr" && <QrCodeDialog peer={selected} open onOpenChange={(v) => !v && setDialog(null)} />}
      {selected && dialog === "sync" && <ConfigSyncDialog peer={selected} close={() => setDialog(null)} />}
      {selected && dialog === "groups" && <GroupsDialog peer={selected} onClose={() => setDialog(null)} />}
      {selected && dialog === "edit" && (
        <Dialog open onOpenChange={(v) => !v && setDialog(null)}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{t("devices.detail.edit")} · {selected.name}</DialogTitle>
            </DialogHeader>
            <EditPeerForm
              peer={selected}
              onSuccess={() => {
                setDialog(null);
                qc.invalidateQueries({ queryKey: ["peers"] });
      qc.invalidateQueries({ queryKey: ["topology"] });
              }}
              onCancel={() => setDialog(null)}
            />
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
