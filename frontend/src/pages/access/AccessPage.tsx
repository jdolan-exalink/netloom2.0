import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FirewallTabs } from "@/pages/access/FirewallTabs";
import { QueryState } from "@/components/ui/page-state";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { accessApi } from "@/api/access";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import type { AccessChange, AccessMatrix, CellAction } from "@/types/access";
import { AccessCheck } from "./AccessCheck";
import { PostureCheckPicker } from "@/pages/posture/PostureCheckPicker";

const NEXT: Record<CellAction, CellAction> = { none: "allow", allow: "deny", deny: "none" };
const key = (g: number, n: number) => `${g}|${n}`;

const CELL_STYLE: Record<CellAction, string> = {
  allow: "border-success/45 bg-success/12 text-on-surface",
  deny: "border-danger/45 bg-danger/12 text-on-surface",
  none: "border-dashed border-outline-variant bg-surface text-on-surface-variant",
};
const DOT: Record<CellAction, string> = { allow: "bg-success", deny: "bg-danger", none: "bg-outline" };

function serverState(m: AccessMatrix): Map<string, CellAction> {
  return new Map(m.cells.map((c) => [key(c.group_id, c.network_id), c.action]));
}

/** Net changes between the server state and the draft (cells back to their original value drop out). */
export function diffDraft(m: AccessMatrix, draft: Map<string, CellAction>): AccessChange[] {
  const base = serverState(m);
  const out: AccessChange[] = [];
  for (const [k, action] of draft) {
    if ((base.get(k) ?? "none") === action) continue;
    const [g, n] = k.split("|").map(Number);
    out.push({ group_id: g, network_id: n, action });
  }
  return out;
}

function savedPendingError(err: unknown): boolean {
  const res = (err as { response?: { status?: number; data?: { saved?: boolean } } } | null)?.response;
  return res?.status === 503 && !!res.data?.saved;
}

export function AccessPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Map<string, CellAction>>(new Map());
  const [reviewing, setReviewing] = useState(false);
  const [savedPending, setSavedPending] = useState(false);
  const [postureCell, setPostureCell] = useState<{ group: number; network: number; ids: number[] } | null>(null);
  const matrixQuery = useQuery({ queryKey: ["access-matrix"], queryFn: () => accessApi.matrix().then((r) => r.data) });
  const m = matrixQuery.data;

  const changes = useMemo(() => {
    if (!m) return [];
    const groups = new Set(m.groups.map((g) => g.id));
    const nets = new Set(m.networks.map((n) => n.id));
    return diffDraft(m, draft).filter((c) => groups.has(c.group_id) && nets.has(c.network_id));
  }, [m, draft]);
  const apply = useMutation({
    mutationFn: () => accessApi.apply(changes).then((r) => r.data),
    onSuccess: (next) => {
      qc.setQueryData(["access-matrix"], next);
      afterSave(false);
    },
    onError: (err: unknown) => {
      // 503 + saved: the database has the change but WireGuard/firewall could not be updated yet.
      const res = (err as { response?: { status?: number; data?: { saved?: boolean } } }).response;
      if (res?.status === 503 && res.data?.saved) {
        qc.invalidateQueries({ queryKey: ["access-matrix"] });
        afterSave(true);
      }
    },
  });

  const savePosture = useMutation({
    mutationFn: (c: { group: number; network: number; ids: number[] }) =>
      accessApi.apply([{ group_id: c.group, network_id: c.network, action: "allow", posture_check_ids: c.ids }]).then((r) => r.data),
    onSuccess: (next) => {
      qc.setQueryData(["access-matrix"], next);
      afterPosture(false);
    },
    onError: (err: unknown) => {
      // Like the main apply: saved, but WireGuard/firewall could not be updated yet.
      const res = (err as { response?: { status?: number; data?: { saved?: boolean } } }).response;
      if (res?.status === 503 && res.data?.saved) {
        qc.invalidateQueries({ queryKey: ["access-matrix"] });
        afterPosture(true);
      }
    },
  });

  function afterPosture(pendingApply: boolean) {
    qc.invalidateQueries({ queryKey: ["posture-checks"] });
    qc.invalidateQueries({ queryKey: ["topology"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
    setPostureCell(null);
    setSavedPending(pendingApply);
  }

  function afterSave(pendingApply: boolean) {
    qc.invalidateQueries({ queryKey: ["topology"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
    setDraft(new Map());
    setReviewing(false);
    setSavedPending(pendingApply);
  }

  if (!m) return <QueryState query={matrixQuery} rows={6}>{null}</QueryState>;

  const base = serverState(m);
  const value = (g: number, n: number): CellAction => draft.get(key(g, n)) ?? base.get(key(g, n)) ?? "none";
  const groupName = new Map(m.groups.map((g) => [g.id, g]));
  const netName = new Map(m.networks.map((n) => [n.id, n.name]));
  const pending = new Set(changes.map((c) => key(c.group_id, c.network_id)));
  const cellChecks = new Map(m.cells.map((c) => [key(c.group_id, c.network_id), c.posture_check_ids ?? []]));

  const cycle = (g: number, n: number) =>
    setDraft((d) => {
      const k = key(g, n);
      const next = new Map(d);
      next.set(k, NEXT[d.get(k) ?? base.get(k) ?? "none"]);
      return next;
    });

  return (
    <div className="flex flex-col gap-5">
      <FirewallTabs />
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("access.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("access.subtitle")}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {changes.length > 0 && (
            <span className="inline-flex min-h-8 items-center rounded-full bg-warning/15 px-3 text-[13px] font-bold text-warning">
              {t("access.pending", { count: changes.length })}
            </span>
          )}
          <button
            type="button"
            onClick={() => setDraft(new Map())}
            disabled={changes.length === 0}
            className="min-h-11 rounded-full border border-outline px-5 text-sm font-bold text-on-surface disabled:opacity-40"
          >
            {t("access.discard")}
          </button>
          <button
            type="button"
            onClick={() => setReviewing(true)}
            disabled={changes.length === 0}
            className="min-h-11 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary disabled:opacity-40"
          >
            {t("access.review")}
          </button>
        </div>
      </header>

      {savedPending && (
        <p role="status" className="rounded-m3-lg border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
          {t("access.savedPending")}
        </p>
      )}

      {!m.firewall_enabled && (
        <p className="flex items-start gap-2.5 rounded-m3-lg border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          {t("access.firewallOff")}
        </p>
      )}

      <div className="flex flex-wrap items-start gap-4">
        <section className="min-w-0 flex-[999_1_560px] overflow-x-auto rounded-m3-xl border border-outline-variant bg-surface-1 p-1.5">
          {m.groups.length === 0 || m.networks.length === 0 ? (
            <p className="px-6 py-12 text-center text-sm text-on-surface-variant">{t("access.empty")}</p>
          ) : (
            <table className="w-full min-w-[640px] border-separate border-spacing-1.5 text-sm">
              <thead>
                <tr>
                  <th scope="col" className="px-2.5 py-2 text-left text-[11px] font-bold uppercase tracking-[0.1em] text-muted-fg">{t("access.group")}</th>
                  {m.networks.map((n) => (
                    <th key={n.id} scope="col" className="px-2.5 py-2 text-left align-bottom">
                      <span className="block font-extrabold text-on-surface">{n.name}</span>
                      <span className="block font-mono text-xs font-medium text-muted-fg">{n.subnet}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {m.groups.map((g) => (
                  <tr key={g.id}>
                    <th scope="row" className="min-w-36 rounded-m3-md bg-surface px-3 py-2.5 text-left">
                      <span className="block font-extrabold text-on-surface">{g.name}</span>
                      <span className="block text-xs font-medium text-muted-fg">{t("access.devices", { count: g.device_count })}</span>
                    </th>
                    {m.networks.map((n) => {
                      const v = value(g.id, n.id);
                      const isPending = pending.has(key(g.id, n.id));
                      return (
                        <td key={n.id} className="p-0">
                          <button
                            type="button"
                            aria-label={t("access.cellLabel", { group: g.name, network: n.name })}
                            onClick={() => cycle(g.id, n.id)}
                            className={cn(
                              "w-full min-h-16 rounded-m3-md border px-3 py-2 text-left text-[13px]",
                              CELL_STYLE[v],
                              isPending && "ring-2 ring-warning ring-inset",
                            )}
                          >
                            <span className="flex items-center gap-1.5 font-extrabold">
                              <span className={cn("size-2 rounded-full", DOT[v])} aria-hidden />
                              {t(`access.cell.${v}`)}
                            </span>
                            <span className="mt-0.5 block text-xs opacity-85">
                              {isPending ? t("access.cell.pending") : t(`access.cell.${v}Hint`)}
                            </span>
                          </button>
                          {v === "allow" && !isPending && base.get(key(g.id, n.id)) === "allow" && (
                            <button
                              type="button"
                              aria-label={t("postureChecks.matrix.buttonAria", { group: g.name, network: n.name })}
                              onClick={() => {
                                savePosture.reset();
                                setPostureCell({ group: g.id, network: n.id, ids: cellChecks.get(key(g.id, n.id)) ?? [] });
                              }}
                              className="mt-1 inline-flex min-h-11 w-full items-center gap-1 rounded-m3-sm px-2 text-left text-xs font-semibold text-on-surface-variant hover:bg-surface-2"
                            >
                              <ShieldCheck className="size-3.5 shrink-0" aria-hidden />
                              {(cellChecks.get(key(g.id, n.id)) ?? []).length > 0
                                ? t("postureChecks.matrix.count", { count: (cellChecks.get(key(g.id, n.id)) ?? []).length })
                                : t("postureChecks.matrix.button")}
                            </button>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
        <aside className="min-w-0 flex-[1_1_300px] lg:max-w-[360px]">
          <AccessCheck />
        </aside>
      </div>

      <Dialog open={postureCell !== null} onOpenChange={(v) => !v && setPostureCell(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {postureCell && t("postureChecks.matrix.title", {
                group: groupName.get(postureCell.group)?.name, network: netName.get(postureCell.network),
              })}
            </DialogTitle>
            <DialogDescription>{t("postureChecks.picker.hint")}</DialogDescription>
          </DialogHeader>
          {postureCell && (
            <PostureCheckPicker
              id="matrix-posture"
              orgId={groupName.get(postureCell.group)?.org_id}
              value={postureCell.ids}
              onChange={(ids) => setPostureCell({ ...postureCell, ids })}
            />
          )}
          {savePosture.isError && !savedPendingError(savePosture.error) && <p role="alert" className="text-sm font-semibold text-danger">{t("postureChecks.matrix.saveError")}</p>}
          <DialogFooter>
            <button type="button" onClick={() => setPostureCell(null)} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface">
              {t("access.cancel")}
            </button>
            <button
              type="button"
              onClick={() => postureCell && savePosture.mutate(postureCell)}
              disabled={savePosture.isPending}
              className="min-h-11 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary disabled:opacity-60"
            >
              {t("postureChecks.matrix.save")}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={reviewing} onOpenChange={(v) => !v && setReviewing(false)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("access.reviewTitle")}</DialogTitle>
            <DialogDescription>{t("access.reviewHint")}</DialogDescription>
          </DialogHeader>
          <ul className="flex flex-col gap-1.5">
            {changes.map((c) => {
              const g = groupName.get(c.group_id);
              if (!g || !netName.has(c.network_id)) return null;
              return (
                <li key={key(c.group_id, c.network_id)} className="rounded-m3-md bg-surface-2 px-3 py-2.5 text-sm text-on-surface">
                  {t(`access.change.${c.action}`, {
                    group: g.name,
                    network: netName.get(c.network_id),
                    devices: t("access.devices", { count: g.device_count }),
                  })}
                </li>
              );
            })}
          </ul>
          {apply.isError && <p className="text-sm font-semibold text-danger">{t("access.applyError")}</p>}
          <DialogFooter>
            <button type="button" onClick={() => setReviewing(false)} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface">
              {t("access.cancel")}
            </button>
            <button
              type="button"
              onClick={() => apply.mutate()}
              disabled={apply.isPending}
              className="min-h-11 rounded-full bg-primary px-5 text-sm font-extrabold text-on-primary disabled:opacity-60"
            >
              {apply.isPending ? t("access.applying") : t("access.apply")}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
