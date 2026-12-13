import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { overlaysApi, type Overlay, type OverlayCreate, type OverlayList } from "@/api/overlays";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { EmptyState, ErrorState, LoadingRows } from "@/components/ui/page-state";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/contexts/AuthContext";
import { roleOf } from "@/lib/roles";
import { cn } from "@/lib/utils";

const card = "rounded-m3-xl border border-outline-variant bg-surface-1 p-6";
const QUERY_KEY = ["overlays"];

function errorText(err: unknown): string {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => (x as { msg?: string }).msg ?? "").join(" ");
  return String(err);
}

function Pill({ children, tone }: { children: React.ReactNode; tone?: "ok" | "muted" | "warn" }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold",
        tone === "ok" && "bg-success/15 text-success",
        tone === "warn" && "bg-warning/15 text-warning",
        (!tone || tone === "muted") && "bg-surface-2 text-on-surface-variant",
      )}
    >
      {children}
    </span>
  );
}

export function OverlaysPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const canManage = roleOf(useAuth().user) === "admin";
  const q = useQuery({ queryKey: QUERY_KEY, queryFn: () => overlaysApi.list().then((r) => r.data) });
  const [editing, setEditing] = useState<Overlay | "new" | null>(null);
  const [removing, setRemoving] = useState<Overlay | null>(null);
  const [actionError, setActionError] = useState("");

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: QUERY_KEY });
    void qc.invalidateQueries({ queryKey: ["peers"] });
  };
  const toggle = useMutation({
    mutationFn: (o: Overlay) => (o.enabled ? overlaysApi.disable(o.id) : overlaysApi.enable(o.id)),
    onMutate: () => setActionError(""),
    onSuccess: refresh,
    onError: (err) => setActionError(errorText(err)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => overlaysApi.remove(id),
    onMutate: () => setActionError(""),
    onSuccess: refresh,
    onError: (err) => setActionError(errorText(err)),
    onSettled: () => setRemoving(null),
  });

  return (
    <div className="space-y-6 pb-16">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("overlays.title")}</h1>
          <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("overlays.intro")}</p>
        </div>
        {canManage && (
          <Button onClick={() => setEditing("new")}>
            <Plus className="size-4" aria-hidden /> {t("overlays.new")}
          </Button>
        )}
      </header>

      {q.isLoading ? (
        <LoadingRows rows={3} />
      ) : q.isError ? (
        <ErrorState message={errorText(q.error)} onRetry={() => void q.refetch()} />
      ) : q.data ? (
        <>
          {q.data.default && (
            <section className={card} aria-labelledby="ov-default">
              <h2 id="ov-default" className="flex items-center gap-2 text-lg font-bold text-on-surface">
                <Layers className="size-5 text-primary" aria-hidden /> {t("overlays.default.title")}
              </h2>
              <p className="mt-1 mb-3 text-sm text-on-surface-variant">{t("overlays.default.desc")}</p>
              <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
                <Fact label={t("overlays.col.interface")} value={q.data.default.interface_name} />
                <Fact label={t("overlays.col.subnet")} value={q.data.default.subnet} />
                <Fact label={t("overlays.col.endpoint")} value={`${q.data.default.endpoint}:${q.data.default.listen_port}`} />
                <Fact label={t("overlays.col.peers")} value={String(q.data.default.peer_count)} />
              </dl>
            </section>
          )}

          <section className={card} aria-labelledby="ov-list">
            <h2 id="ov-list" className="text-lg font-bold text-on-surface">{t("overlays.list.title")}</h2>
            <p className="mt-1 mb-4 max-w-3xl text-sm text-on-surface-variant">{t("overlays.list.desc")}</p>
            {actionError && <p role="alert" className="mb-3 text-sm font-semibold text-danger">{actionError}</p>}
            {!q.data.overlays.length ? (
              <EmptyState message={t("overlays.empty")} />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-[11px] font-bold tracking-[0.1em] text-muted-fg uppercase">
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.name")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.interface")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.subnet")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.endpoint")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.peers")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.isolation")}</th>
                      <th scope="col" className="py-2 pr-3">{t("overlays.col.enabled")}</th>
                      <th scope="col" className="py-2"><span className="sr-only">{t("overlays.col.actions")}</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {q.data.overlays.map((o) => (
                      <tr key={o.id} className="border-t border-surface-2">
                        <td className="py-2.5 pr-3">
                          <span className="font-semibold text-on-surface">{o.name}</span>
                          {o.description && <span className="block text-xs text-on-surface-variant">{o.description}</span>}
                        </td>
                        <td className="py-2.5 pr-3 font-mono text-on-surface-variant">{o.interface_name}</td>
                        <td className="py-2.5 pr-3 font-mono text-on-surface">{o.subnet}</td>
                        <td className="py-2.5 pr-3 font-mono text-on-surface-variant">{o.effective_endpoint}:{o.listen_port}/udp</td>
                        <td className="py-2.5 pr-3 text-on-surface">{o.peer_count}</td>
                        <td className="py-2.5 pr-3">
                          {o.isolated
                            ? <Pill tone="ok">{t("overlays.isolated")}</Pill>
                            : <Pill tone="warn">{t("overlays.reachesDefault")}</Pill>}
                        </td>
                        <td className="py-2.5 pr-3">
                          <Switch
                            checked={o.enabled}
                            disabled={!canManage || toggle.isPending}
                            onCheckedChange={() => toggle.mutate(o)}
                            aria-label={t("overlays.toggle", { name: o.name })}
                          />
                        </td>
                        <td className="py-2.5 text-right whitespace-nowrap">
                          {canManage && (
                            <>
                              <button
                                type="button"
                                onClick={() => setEditing(o)}
                                aria-label={t("overlays.edit", { name: o.name })}
                                className="inline-flex size-11 items-center justify-center rounded-full text-on-surface-variant hover:bg-surface-2"
                              >
                                <Pencil className="size-4" aria-hidden />
                              </button>
                              <button
                                type="button"
                                onClick={() => setRemoving(o)}
                                aria-label={t("overlays.delete", { name: o.name })}
                                className="inline-flex size-11 items-center justify-center rounded-full text-danger hover:bg-danger/10"
                              >
                                <Trash2 className="size-4" aria-hidden />
                              </button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <p className="max-w-3xl text-xs text-on-surface-variant">{t("overlays.limitations")}</p>
        </>
      ) : null}

      {editing && q.data && (
        <OverlayDialog
          overlay={editing === "new" ? null : editing}
          list={q.data}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            refresh();
          }}
        />
      )}
      {removing && (
        <ConfirmDialog
          open
          danger
          busy={remove.isPending}
          title={t("overlays.deleteTitle", { name: removing.name })}
          body={removing.peer_count ? t("overlays.deleteBlocked", { count: removing.peer_count }) : t("overlays.deleteBody")}
          action={t("overlays.deleteAction")}
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing.id)}
        />
      )}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[11px] font-bold tracking-[0.1em] text-muted-fg uppercase">{label}</dt>
      <dd className="font-mono text-on-surface">{value}</dd>
    </div>
  );
}

interface FormState {
  name: string;
  subnet: string;
  interface_name: string;
  listen_port: string;
  endpoint: string;
  dns: string;
  mtu: string;
  description: string;
  isolated: boolean;
}

function OverlayDialog({
  overlay,
  list,
  onClose,
  onSaved,
}: {
  overlay: Overlay | null;
  list: OverlayList;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const creating = overlay === null;
  const [form, setForm] = useState<FormState>({
    name: overlay?.name ?? "",
    subnet: overlay?.subnet ?? "",
    interface_name: overlay?.interface_name ?? "",
    listen_port: overlay ? String(overlay.listen_port) : "",
    endpoint: overlay?.endpoint ?? "",
    dns: overlay?.dns ?? "",
    mtu: overlay?.mtu ? String(overlay.mtu) : "1420",
    description: overlay?.description ?? "",
    isolated: overlay?.isolated ?? true,
  });
  const set = (k: keyof FormState) => (e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const save = useMutation({
    mutationFn: () => {
      const common = {
        name: form.name.trim(),
        listen_port: form.listen_port ? Number(form.listen_port) : null,
        endpoint: form.endpoint.trim() || null,
        dns: form.dns.trim() || null,
        mtu: form.mtu ? Number(form.mtu) : null,
        description: form.description.trim() || null,
        isolated: form.isolated,
      };
      if (creating) {
        const body: OverlayCreate = { ...common, subnet: form.subnet.trim(), interface_name: form.interface_name.trim() || null };
        return overlaysApi.create(body);
      }
      const { listen_port, ...rest } = common;
      return overlaysApi.update(overlay.id, listen_port ? { ...rest, listen_port } : rest);
    },
    onSuccess: onSaved,
  });

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{creating ? t("overlays.form.createTitle") : t("overlays.form.editTitle", { name: overlay.name })}</DialogTitle>
          <DialogDescription>{creating ? t("overlays.form.createDesc") : t("overlays.form.editDesc")}</DialogDescription>
        </DialogHeader>
        <form
          id="overlay-form"
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label={t("overlays.form.name")} className="sm:col-span-2">
            <Input value={form.name} onChange={set("name")} required maxLength={64} />
          </Field>
          <Field label={t("overlays.form.subnet")} hint={creating ? t("overlays.form.subnetHint") : t("overlays.form.fixed")}>
            <Input value={form.subnet} onChange={set("subnet")} placeholder="10.60.0.0/24" required disabled={!creating} />
          </Field>
          <Field label={t("overlays.form.interface")} hint={creating ? t("overlays.form.auto") : t("overlays.form.fixed")}>
            <Input value={form.interface_name} onChange={set("interface_name")} placeholder={list.suggested_interface} disabled={!creating} />
          </Field>
          <Field label={t("overlays.form.port")} hint={t("overlays.form.portHint")}>
            <Input value={form.listen_port} onChange={set("listen_port")} placeholder={String(list.suggested_port)} inputMode="numeric" />
          </Field>
          <Field label={t("overlays.form.endpoint")} hint={t("overlays.form.endpointHint", { endpoint: list.default?.endpoint ?? "" })}>
            <Input value={form.endpoint} onChange={set("endpoint")} placeholder={list.default?.endpoint ?? ""} />
          </Field>
          <Field label={t("overlays.form.dns")} hint={t("overlays.form.dnsHint")}>
            <Input value={form.dns} onChange={set("dns")} placeholder="1.1.1.1" />
          </Field>
          <Field label={t("overlays.form.mtu")}>
            <Input value={form.mtu} onChange={set("mtu")} inputMode="numeric" />
          </Field>
          <Field label={t("overlays.form.description")} className="sm:col-span-2">
            <Input value={form.description} onChange={set("description")} maxLength={500} />
          </Field>
          <label className="flex items-start gap-3 sm:col-span-2">
            <Switch
              checked={form.isolated}
              onCheckedChange={(v) => setForm((f) => ({ ...f, isolated: v }))}
              aria-label={t("overlays.form.isolated")}
            />
            <span className="text-sm">
              <span className="font-semibold text-on-surface">{t("overlays.form.isolated")}</span>
              <span className="block text-xs text-on-surface-variant">{t("overlays.form.isolatedHint")}</span>
            </span>
          </label>
        </form>
        {save.isError && <p role="alert" className="text-sm text-danger">{errorText(save.error)}</p>}
        <DialogFooter>
          <button
            type="button"
            onClick={onClose}
            className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
          >
            {t("common.cancel")}
          </button>
          <button
            type="submit"
            form="overlay-form"
            disabled={save.isPending}
            className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
          >
            {creating ? t("overlays.form.create") : t("overlays.form.save")}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Field({ label, hint, className, children }: { label: string; hint?: string; className?: string; children: React.ReactNode }) {
  return (
    <label className={cn("flex flex-col gap-1 text-sm font-semibold text-on-surface", className)}>
      {label}
      {children}
      {hint && <span className="text-xs font-normal text-on-surface-variant">{hint}</span>}
    </label>
  );
}
