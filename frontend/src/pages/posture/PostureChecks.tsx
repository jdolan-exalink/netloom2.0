import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ListChecks, Pencil, Plus, Trash2 } from "lucide-react";
import {
  postureChecksApi, type NetworkRule, type PostureCheck, type PostureCheckInUse, type PostureCheckInput,
} from "@/api/posture-checks";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { PLATFORMS, REQUIREMENTS, requirementLabelKey } from "@/pages/settings/PostureSettings";
import { errorDetail } from "@/lib/roles";
import { usePostureChecks } from "./PostureCheckPicker";
import { LocationFields, NetworkFields, ProcessFields } from "./RequirementFields";

const EMPTY: PostureCheckInput = {
  name: "", description: null, min_os: {}, disk_encryption: false, antivirus: false, firewall: false, managed: false,
  location: null, network: null, processes: {},
};

/** The form keeps every section filled in; empty lists go to the server as "no requirement". */
type FormState = Omit<PostureCheckInput, "location" | "network"> & {
  location: NonNullable<PostureCheckInput["location"]>;
  network: { public: NonNullable<NetworkRule["public"]>; local: NonNullable<NetworkRule["local"]> };
};

function toForm(c: PostureCheckInput): FormState {
  return {
    ...c,
    min_os: { ...c.min_os },
    location: c.location ?? { action: "allow", countries: [] },
    network: {
      public: c.network?.public ?? { action: "allow", cidrs: [] },
      local: c.network?.local ?? { action: "allow", cidrs: [] },
    },
    processes: { ...c.processes },
  };
}

function fromForm(f: FormState): PostureCheckInput {
  const range = (r: FormState["network"]["public"]) => (r.cidrs.length ? r : null);
  const network = { public: range(f.network.public), local: range(f.network.local) };
  const processes = Object.fromEntries(Object.entries(f.processes).filter(([, v]) => v.length > 0));
  return {
    ...f,
    name: f.name.trim(),
    description: f.description?.trim() || null,
    location: f.location.countries.length ? f.location : null,
    network: network.public || network.local ? network : null,
    processes,
  };
}

function errorStatus(err: unknown): number | undefined {
  return (err as { response?: { status?: number } }).response?.status;
}

/** Acceso → Postura → Checks por regla: named requirements that allow rules may require. */
export function PostureChecks() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const query = usePostureChecks();
  const [editing, setEditing] = useState<PostureCheck | "new" | null>(null);
  const [deleting, setDeleting] = useState<PostureCheck | null>(null);
  const [inUse, setInUse] = useState<PostureCheckInUse["rules"] | null>(null);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["posture-checks"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
    qc.invalidateQueries({ queryKey: ["policies"] });
    qc.invalidateQueries({ queryKey: ["access-matrix"] });
  };

  const remove = useMutation({
    mutationFn: ({ id, force }: { id: number; force: boolean }) => postureChecksApi.remove(id, force),
    onSuccess: () => {
      refresh();
      setDeleting(null);
      setInUse(null);
    },
    onError: (err: unknown) => {
      const res = (err as { response?: { status?: number; data?: { detail?: PostureCheckInUse } } }).response;
      if (res?.status === 409 && res.data?.detail?.rules) setInUse(res.data.detail.rules);
    },
  });

  const summary = (c: PostureCheck): string => {
    const parts = REQUIREMENTS.filter((k) => c[k]).map((k) => t(requirementLabelKey(k)));
    for (const p of PLATFORMS) {
      if (c.min_os[p.key]) parts.push(t("postureChecks.minOsSummary", { platform: p.label, version: c.min_os[p.key] }));
    }
    if (c.location?.countries.length) {
      parts.push(t(`postureChecks.summary.location.${c.location.action}`, { countries: c.location.countries.join(", ") }));
    }
    for (const key of ["public", "local"] as const) {
      const r = c.network?.[key];
      if (r?.cidrs.length) parts.push(t(`postureChecks.summary.${key}.${r.action}`, { count: r.cidrs.length }));
    }
    const processes = Object.values(c.processes ?? {}).reduce((n, v) => n + v.length, 0);
    if (processes) parts.push(t("postureChecks.summary.processes", { count: processes }));
    return parts.length ? parts.join(" · ") : t("postureChecks.none");
  };

  const checks = query.data ?? [];
  return (
    <section aria-labelledby="posture-checks-title" className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="posture-checks-title" className="flex items-center gap-2 text-lg font-bold text-on-surface">
            <ListChecks className="size-5" aria-hidden /> {t("postureChecks.title")}
          </h2>
          <p className="mt-1 max-w-2xl text-sm text-on-surface-variant">{t("postureChecks.intro")}</p>
        </div>
        <button
          type="button"
          onClick={() => setEditing("new")}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-full bg-primary px-5 text-sm font-bold text-on-primary"
        >
          <Plus className="size-4" aria-hidden /> {t("postureChecks.new")}
        </button>
      </div>

      {query.isLoading ? (
        <p className="text-sm text-on-surface-variant">{t("postureChecks.loading")}</p>
      ) : checks.length === 0 ? (
        <p className="rounded-m3-md bg-surface px-4 py-6 text-center text-sm text-on-surface-variant">{t("postureChecks.empty")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-outline-variant text-left text-xs text-on-surface-variant">
                <th scope="col" className="px-3 py-2 font-semibold">{t("postureChecks.col.name")}</th>
                <th scope="col" className="px-3 py-2 font-semibold">{t("postureChecks.col.requirements")}</th>
                <th scope="col" className="px-3 py-2 font-semibold">{t("postureChecks.col.rules")}</th>
                <th scope="col" className="px-3 py-2 font-semibold">{t("postureChecks.col.failing")}</th>
                <th scope="col" className="px-3 py-2 text-right font-semibold">{t("postureChecks.col.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {checks.map((c) => (
                <tr key={c.id} className="border-b border-outline-variant/40 last:border-0">
                  <th scope="row" className="px-3 py-2.5 text-left font-semibold text-on-surface">
                    {c.name}
                    {c.description && <span className="block text-xs font-normal text-on-surface-variant">{c.description}</span>}
                  </th>
                  <td className="px-3 py-2.5 text-on-surface-variant">{summary(c)}</td>
                  <td className="px-3 py-2.5 text-on-surface">{t("postureChecks.rules", { count: c.rule_count })}</td>
                  <td className={c.failing_devices > 0 ? "px-3 py-2.5 font-semibold text-danger" : "px-3 py-2.5 text-on-surface"}>
                    {t("postureChecks.failing", { count: c.failing_devices })}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex justify-end gap-1">
                      <button
                        type="button"
                        aria-label={t("postureChecks.editAria", { name: c.name })}
                        onClick={() => setEditing(c)}
                        className="inline-flex size-11 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-2"
                      >
                        <Pencil className="size-4" aria-hidden />
                      </button>
                      <button
                        type="button"
                        aria-label={t("postureChecks.deleteAria", { name: c.name })}
                        onClick={() => { setInUse(null); remove.reset(); setDeleting(c); }}
                        className="inline-flex size-11 items-center justify-center rounded-full text-danger hover:bg-danger/10"
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editing && (
        <CheckForm
          initial={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => { refresh(); setEditing(null); }}
        />
      )}

      <ConfirmDialog
        open={deleting !== null}
        title={t("postureChecks.deleteDialog.title", { name: deleting?.name ?? "" })}
        body={t("postureChecks.deleteDialog.body")}
        action={inUse ? t("postureChecks.deleteDialog.forceAction") : t("postureChecks.deleteDialog.action")}
        danger
        busy={remove.isPending}
        onConfirm={() => deleting && remove.mutate({ id: deleting.id, force: inUse !== null })}
        onCancel={() => { setDeleting(null); setInUse(null); }}
      >
        {inUse && (
          <div className="space-y-1.5 text-sm text-on-surface">
            <p>{t("postureChecks.deleteDialog.inUse")}</p>
            <ul className="list-disc pl-5">
              {inUse.map((r) => <li key={`${r.kind}-${r.id}`}>{t(`postureChecks.rule.${r.kind}`, { label: r.label })}</li>)}
            </ul>
          </div>
        )}
        {remove.isError && errorStatus(remove.error) !== 409 && (
          <p role="alert" className="text-sm text-danger">{t("postureChecks.deleteDialog.error")}</p>
        )}
      </ConfirmDialog>
    </section>
  );
}

function CheckForm({ initial, onClose, onSaved }: { initial: PostureCheck | null; onClose: () => void; onSaved: () => void }) {
  const { t } = useTranslation();
  const [form, setForm] = useState<FormState>(() =>
    toForm(
      initial
        ? {
            name: initial.name, description: initial.description, min_os: initial.min_os,
            disk_encryption: initial.disk_encryption, antivirus: initial.antivirus, firewall: initial.firewall,
            managed: initial.managed, location: initial.location, network: initial.network, processes: initial.processes ?? {},
          }
        : EMPTY,
    ),
  );
  const set = (patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch }));
  const save = useMutation({
    mutationFn: () => {
      const body = fromForm(form);
      return initial ? postureChecksApi.update(initial.id, body) : postureChecksApi.create(body);
    },
    onSuccess: onSaved,
  });

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <form
          onSubmit={(e) => { e.preventDefault(); save.mutate(); }}
          className="space-y-4"
        >
          <DialogHeader>
            <DialogTitle>{initial ? t("postureChecks.form.titleEdit") : t("postureChecks.form.titleNew")}</DialogTitle>
            <DialogDescription>{t("postureChecks.form.desc")}</DialogDescription>
          </DialogHeader>
          <label className="block space-y-1 text-sm text-on-surface">
            <span className="block">{t("postureChecks.form.name")}</span>
            <Input required maxLength={80} value={form.name} onChange={(e) => set({ name: e.target.value })} />
          </label>
          <label className="block space-y-1 text-sm text-on-surface">
            <span className="block">{t("postureChecks.form.description")}</span>
            <Input value={form.description ?? ""} onChange={(e) => set({ description: e.target.value })} />
          </label>
          <fieldset className="space-y-1">
            <legend className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">{t("settings.posture.requirements")}</legend>
            {REQUIREMENTS.map((key) => (
              <label key={key} className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-on-surface">
                <input type="checkbox" checked={form[key]} onChange={(e) => set({ [key]: e.target.checked })} />
                {t(requirementLabelKey(key))}
              </label>
            ))}
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">{t("settings.posture.minOs")}</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              {PLATFORMS.map((p) => (
                <label key={p.key} className="space-y-1 text-sm text-on-surface">
                  <span className="block">{p.label}</span>
                  <Input
                    aria-label={t("settings.posture.minOsLabel", { platform: p.label })}
                    value={form.min_os[p.key] ?? ""}
                    placeholder="10.0.19045"
                    onChange={(e) => set({ min_os: { ...form.min_os, [p.key]: e.target.value } })}
                  />
                </label>
              ))}
            </div>
          </fieldset>
          <LocationFields value={form.location} onChange={(location) => set({ location })} />
          <NetworkFields
            value={form.network}
            onChange={(n) => set({ network: { public: n.public ?? form.network.public, local: n.local ?? form.network.local } })}
          />
          <ProcessFields value={form.processes} onChange={(processes) => set({ processes })} />
          {save.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorStatus(save.error) === 409
                ? t("postureChecks.form.nameTaken")
                : errorDetail(save.error) ?? t("postureChecks.form.saveError")}
            </p>
          )}
          <DialogFooter>
            <button type="button" onClick={onClose} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface">
              {t("common.cancel")}
            </button>
            <button
              type="submit"
              disabled={save.isPending || !form.name.trim()}
              className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-50"
            >
              {t("postureChecks.form.save")}
            </button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
