import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Copy, RefreshCw, Router, Server, Settings2, Smartphone, UploadCloud } from "lucide-react";
import { syncApi, type RouterResult, type RouterTarget, type SyncItem, type SyncState } from "@/api/sync";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { RouterDialog } from "./RouterDialog";
import { errorText } from "./errors";
import { CHANNEL_LABEL, STATE_LABEL, STATE_VARIANT, VENDOR_LABEL } from "./labels";
import { copyText } from "@/lib/clipboard";

type Filter = "all" | "pending" | "routers" | "clients";

interface Pending {
  router: RouterTarget;
  mode: "sync" | "deploy";
  preview?: RouterResult;
}

/** Copies the command list so it can be pasted into the router by hand. */
function CopyCommands({ commands }: { commands: string[] }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    const ok = await copyText(commands.join("\n"));
    if (!ok) return;
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };
  return (
    <Button
      size="sm"
      variant="ghost"
      onClick={() => void copy()}
      aria-label={copied ? t("routers.copy.copiedAria") : t("routers.copy.copyAria")}
    >
      {copied ? <CheckCircle2 className="mr-1.5 size-3.5" aria-hidden /> : <Copy className="mr-1.5 size-3.5" aria-hidden />}
      {copied ? t("routers.copy.copied") : t("routers.copy.copy")}
    </Button>
  );
}

export function SyncPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<Filter>("pending");
  const [editing, setEditing] = useState<{ item: SyncItem } | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [result, setResult] = useState<{ name: string; result: RouterResult } | null>(null);
  const query = useQuery({ queryKey: ["sync-overview"], queryFn: () => syncApi.overview().then((r) => r.data), refetchInterval: 20000 });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["sync-overview"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
  };

  const action = useMutation({
    mutationFn: async ({ router, kind }: { router: RouterTarget; kind: "test" | "check" | "sync" | "deploy" }) =>
      (await syncApi[kind](router.id)).data,
    onSuccess: (data, vars) => {
      setResult({ name: vars.router.peer_name ?? vars.router.host, result: data });
      setPending(null);
      refresh();
    },
    onError: (err, vars) => {
      setResult({ name: vars.router.peer_name ?? vars.router.host, result: { ok: false, status: "error", message: errorText(err) } });
      setPending(null);
    },
  });
  const previewMut = useMutation({
    mutationFn: async (p: Pending) => ({ ...p, preview: (await syncApi.preview(p.router.id, p.mode)).data }),
    onSuccess: (p) => setPending(p),
    onError: (err, p) => setResult({ name: p.router.peer_name ?? p.router.host, result: { ok: false, status: "error", message: errorText(err) } }),
  });
  const syncAll = useMutation({
    mutationFn: () => syncApi.syncOutdatedRouters().then((r) => r.data),
    onSuccess: (data) => {
      const failed = data.results.filter((r) => !r.ok);
      setResult({
        name: t("routers.syncAll.name"),
        result: {
          ok: failed.length === 0,
          status: failed.length ? "error" : "in_sync",
          message: data.total === 0 ? t("routers.syncAll.nothing") : t("routers.syncAll.done", { synced: data.synced, total: data.total }),
          differences: failed.map((r) => r.message),
        },
      });
      refresh();
    },
    onError: (err) => setResult({ name: t("routers.syncAll.name"), result: { ok: false, status: "error", message: errorText(err) } }),
  });

  const items = query.data?.items ?? [];
  const visible = useMemo(() => items.filter((i) => {
    if (filter === "pending") return i.state !== "in_sync" && i.state !== "disabled";
    if (filter === "routers") return i.peer_type === "branch_office";
    if (filter === "clients") return i.peer_type !== "branch_office";
    return true;
  }), [items, filter]);
  const counts = query.data?.counts ?? {};
  const outdatedRouters = items.filter((i) => i.router && i.router.applied_revision !== null && i.state !== "in_sync").length;
  const busy = action.isPending || previewMut.isPending;

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2"><RefreshCw className="h-5 w-5" />{t("routers.title")}</CardTitle>
              <CardDescription>
                {t("routers.description")}
              </CardDescription>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => query.refetch()} disabled={query.isFetching}><RefreshCw className="h-4 w-4" />{t("routers.refresh")}</Button>
              <Button onClick={() => syncAll.mutate()} disabled={syncAll.isPending || outdatedRouters === 0}>
                <UploadCloud className="h-4 w-4" />{syncAll.isPending ? t("routers.syncing") : t("routers.syncRouters", { n: outdatedRouters })}
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-2" role="group" aria-label={t("routers.filters.label")}>
            {([["pending", "routers.filters.pending"], ["all", "routers.filters.all"], ["routers", "routers.filters.routers"], ["clients", "routers.filters.clients"]] as [Filter, string][]).map(([id, labelKey]) => (
              <Button key={id} size="sm" variant={filter === id ? "default" : "outline"} aria-pressed={filter === id} onClick={() => setFilter(id)}>{t(labelKey)}</Button>
            ))}
            <span className="ml-auto flex flex-wrap items-center gap-2 text-sm text-on-surface-variant">
              {(Object.keys(STATE_LABEL) as SyncState[]).filter((s) => counts[s]).map((s) => (
                <Badge key={s} variant={STATE_VARIANT[s]}>{STATE_LABEL[s]}: {counts[s]}</Badge>
              ))}
            </span>
          </div>
          {query.isLoading && <p role="status">{t("routers.loading")}</p>}
          {query.error && <p role="alert" className="text-danger">{t("routers.loadError", { error: errorText(query.error) })}</p>}
          {result && <ResultPanel name={result.name} result={result.result} onClose={() => setResult(null)} />}
          {!query.isLoading && visible.length === 0 && (
            <p className="flex items-center gap-2 text-sm text-on-surface-variant"><CheckCircle2 className="h-4 w-4" />
              {filter === "pending" ? t("routers.allUpToDate") : t("routers.noItems")}</p>
          )}
          {visible.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b text-left">{[t("routers.col.name"), t("routers.col.channel"), t("routers.col.state"), t("routers.col.revision"), ""].map((h) => <th key={h} className="p-3">{h}</th>)}</tr></thead>
                <tbody>
                  {visible.map((item) => (
                    <tr key={item.peer_id} className="border-b align-top">
                      <td className="p-3">
                        <div className="flex items-center gap-2 font-medium">
                          {item.peer_type === "branch_office" ? <Server className="h-4 w-4" /> : <Smartphone className="h-4 w-4" />}{item.name}
                        </div>
                        {item.user && <p className="text-xs text-on-surface-variant">{item.user}</p>}
                      </td>
                      <td className="p-3">
                        {CHANNEL_LABEL[item.channel]}
                        {item.router && <p className="font-mono text-xs text-on-surface-variant">{VENDOR_LABEL[item.router.vendor]} · {item.router.host} · {item.router.interface_name}{item.router.auto_sync ? ` · ${t("routers.automatic")}` : ""}</p>}
                      </td>
                      <td className="p-3">
                        <Badge variant={STATE_VARIANT[item.state]}>{STATE_LABEL[item.state]}</Badge>
                        <p className="mt-1 max-w-md text-xs text-on-surface-variant">{item.message}</p>
                      </td>
                      <td className="p-3 font-mono text-xs">{item.applied_revision ?? "—"} / {item.config_revision}</td>
                      <td className="p-3">
                        <RowActions
                          item={item}
                          busy={busy}
                          onEdit={() => setEditing({ item })}
                          onRun={(router, kind) => action.mutate({ router, kind })}
                          onPreview={(router, mode) => previewMut.mutate({ router, mode })}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {editing && (
        <RouterDialog
          item={editing.item}
          onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); refresh(); }}
        />
      )}

      <Dialog open={!!pending} onOpenChange={(v) => !v && setPending(null)}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{pending?.mode === "deploy" ? t("routers.preview.deployTitle") : t("routers.preview.syncTitle")}: {pending?.router.peer_name}</DialogTitle>
            <DialogDescription>
              {pending?.preview?.ok === false
                ? pending.preview.message
                : pending?.preview?.commands?.length
                  ? t("routers.preview.changes")
                  : t("routers.preview.upToDate")}
            </DialogDescription>
          </DialogHeader>
          {!!pending?.preview?.commands?.length && (
            <div className="overflow-hidden rounded-md border border-outline-variant bg-surface-2">
              <div className="flex items-center justify-between gap-2 border-b border-outline-variant px-2 py-0.5">
                <span className="pl-1 text-[11px] font-bold uppercase tracking-wide text-muted-fg">{t("routers.preview.commands")}</span>
                <CopyCommands commands={pending.preview.commands} />
              </div>
              <pre className="max-h-72 overflow-auto p-3 font-mono text-xs whitespace-pre-wrap">{pending.preview.commands.join("\n")}</pre>
            </div>
          )}
          {pending?.preview?.warnings?.map((w) => <p key={w} className="flex gap-2 text-sm text-amber-600"><AlertTriangle className="h-4 w-4 shrink-0" />{w}</p>)}
          <DialogFooter>
            <Button variant="outline" onClick={() => setPending(null)}>{t("common.cancel")}</Button>
            <Button
              disabled={action.isPending || pending?.preview?.ok === false || !pending?.preview?.commands?.length}
              onClick={() => pending && action.mutate({ router: pending.router, kind: pending.mode })}
            >
              {action.isPending ? t("routers.preview.applying") : t("routers.preview.apply")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function RowActions({ item, busy, onEdit, onRun, onPreview }: {
  item: SyncItem;
  busy: boolean;
  onEdit: () => void;
  onRun: (router: RouterTarget, kind: "test" | "check") => void;
  onPreview: (router: RouterTarget, mode: "sync" | "deploy") => void;
}) {
  const { t } = useTranslation();
  const r = item.router;
  if (r) {
    const deployed = r.applied_revision !== null || ["in_sync", "drift"].includes(r.last_status);
    return (
      <div className="flex flex-wrap justify-end gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => onRun(r, "check")}>{t("routers.row.check")}</Button>
        {deployed
          ? <Button size="sm" disabled={busy} onClick={() => onPreview(r, "sync")}>{t("routers.row.sync")}</Button>
          : <Button size="sm" disabled={busy} onClick={() => onPreview(r, "deploy")}>{t("routers.row.deploy")}</Button>}
        <Button size="sm" variant="ghost" aria-label={t("routers.row.configureSsh", { name: item.name })} onClick={onEdit}><Settings2 className="h-4 w-4" /></Button>
      </div>
    );
  }
  if (item.peer_type === "branch_office") {
    return <div className="flex justify-end"><Button size="sm" variant="outline" onClick={onEdit}><Router className="h-4 w-4" />{t("routers.row.manageSsh")}</Button></div>;
  }
  if (item.channel === "manual" && item.state !== "in_sync") {
    return <div className="flex justify-end"><Link to="/peers" className="text-sm text-primary underline">{t("routers.row.redownload")}</Link></div>;
  }
  return null;
}

function ResultPanel({ name, result, onClose }: { name: string; result: RouterResult; onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <div role={result.ok ? "status" : "alert"} className={`space-y-2 rounded-md border p-3 text-sm ${result.ok ? "border-green-600/40" : "border-danger/50"}`}>
      <div className="flex items-start justify-between gap-2">
        <p className="font-medium">{result.ok ? <CheckCircle2 className="mr-1 inline h-4 w-4 text-green-600" /> : <AlertTriangle className="mr-1 inline h-4 w-4 text-danger" />}{name}: {result.message}</p>
        <Button size="sm" variant="ghost" onClick={onClose}>{t("common.close")}</Button>
      </div>
      {result.identity && <p className="text-on-surface-variant">{t("routers.result.device", { identity: result.identity })}{result.host_key_fingerprint ? t("routers.result.fingerprint", { fingerprint: result.host_key_fingerprint }) : ""}</p>}
      {!!result.differences?.length && !result.ok && <ul className="list-disc pl-5">{result.differences.map((d) => <li key={d}>{d}</li>)}</ul>}
      {!!result.commands?.length && (
        <details>
          <summary className="cursor-pointer text-on-surface-variant">{t("routers.result.applied", { n: result.commands.length })}</summary>
          <div className="mt-2 flex justify-end">
            <CopyCommands commands={result.commands} />
          </div>
          <pre className="overflow-auto rounded-md bg-surface-2 p-2 font-mono text-xs whitespace-pre-wrap">{result.commands.join("\n")}</pre>
        </details>
      )}
      {[...(result.warnings ?? []), ...(result.notes ?? [])].map((n) => <p key={n} className="text-xs text-amber-600">{n}</p>)}
    </div>
  );
}
