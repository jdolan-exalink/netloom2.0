import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ExternalLink } from "lucide-react";
import {
  eventExportApi,
  type Destination,
  type DestinationInput,
  type DestinationKind,
  type SyslogConfig,
  type WebhookConfig,
} from "@/api/event-export";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { QueryState } from "@/components/ui/page-state";
import { cn } from "@/lib/utils";
import { useOrganizations } from "@/lib/useOrganizations";

const DOCS = "https://github.com/jdolan-exalink/netloom2.0/blob/main/docs/SIEM.md";
const SECTION = "rounded-m3-lg border border-outline-variant bg-surface-1 p-5";
const SELECT = "h-10 w-full rounded-m3-md border bg-surface px-2";
const BUTTON = "rounded-full border px-3 py-1 text-xs";

/** The server's reason (FastAPI `detail`: text, or a 422 list), else null. */
function reason(err: unknown): string | null {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => String((d as { msg?: string }).msg ?? "").replace(/^Value error, /, "")).join(". ");
  return null;
}

/** Naive UTC timestamps from the API → local time. */
function when(iso: string): string {
  return new Date(iso + (iso.endsWith("Z") ? "" : "Z")).toLocaleString();
}

type State = "active" | "paused" | "error";

function stateOf(d: Destination): State {
  if (!d.enabled) return "paused";
  return d.status.last_error ? "error" : "active";
}

interface Form {
  name: string;
  kind: DestinationKind;
  enabled: boolean;
  url: string;
  format: string;
  headerName: string;
  headerValue: string;
  clearHeader: boolean;
  hmacSecret: string;
  clearHmac: boolean;
  host: string;
  port: string;
  transport: SyslogConfig["transport"];
  facility: string;
  caPem: string;
  allOrgs: boolean;
  orgIds: number[];
  prefixes: string;
  connectionEvents: boolean;
}

const EMPTY: Form = {
  name: "", kind: "webhook", enabled: true, url: "", format: "json", headerName: "", headerValue: "", clearHeader: false,
  hmacSecret: "", clearHmac: false, host: "", port: "514", transport: "udp", facility: "13", caPem: "",
  allOrgs: true, orgIds: [], prefixes: "", connectionEvents: false,
};

function formOf(d: Destination): Form {
  const c = d.config;
  return {
    ...EMPTY,
    name: d.name, kind: d.kind, enabled: d.enabled, format: c.format ?? "json",
    url: "", headerName: c.header_name ?? "",
    host: c.host ?? "", port: String(c.port ?? 514), transport: c.transport ?? "udp",
    facility: String(c.facility ?? 13), caPem: c.ca_pem ?? "",
    allOrgs: !d.org_ids, orgIds: d.org_ids ?? [],
    prefixes: (d.action_prefixes ?? []).join(", "), connectionEvents: d.connection_events,
  };
}

function bodyOf(f: Form, editing: Destination | null): DestinationInput {
  // The URL is write-only (it may carry a token): editing without retyping it keeps the saved one.
  const url = f.url.trim();
  const config: WebhookConfig | SyslogConfig = f.kind === "webhook"
    ? { ...(url || !editing ? { url } : {}), header_name: f.headerName.trim() || null, format: f.format as WebhookConfig["format"] }
    : {
        host: f.host.trim(), port: Number(f.port), transport: f.transport, format: f.format as SyslogConfig["format"],
        facility: Number(f.facility), ca_pem: f.transport === "tls" && f.caPem.trim() ? f.caPem.trim() : null,
      };
  const prefixes = f.prefixes.split(/[\s,]+/).map((p) => p.trim()).filter(Boolean);
  const body: DestinationInput = {
    name: f.name.trim(), enabled: f.enabled, config,
    org_ids: f.allOrgs ? null : f.orgIds,
    action_prefixes: prefixes.length ? prefixes : null,
    connection_events: f.connectionEvents,
  };
  if (!editing) body.kind = f.kind;
  if (f.kind === "webhook") {
    // Write-only secrets: sent only when typed, or "" to clear the saved one.
    if (f.headerValue) body.header_value = f.headerValue;
    else if (editing && f.clearHeader) body.header_value = "";
    if (f.hmacSecret) body.hmac_secret = f.hmacSecret;
    else if (editing && f.clearHmac) body.hmac_secret = "";
  }
  return body;
}

function Field({ label, children, wide = false }: { label: string; children: React.ReactNode; wide?: boolean }) {
  return (
    <label className={cn("space-y-1 text-sm text-on-surface", wide && "sm:col-span-2")}>
      <span className="block">{label}</span>
      {children}
    </label>
  );
}

function Check({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm text-on-surface">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function DestinationForm({ editing, onDone }: { editing: Destination | null; onDone: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { orgs, multi } = useOrganizations();
  const [f, setF] = useState<Form>(editing ? formOf(editing) : EMPTY);
  const set = <K extends keyof Form>(k: K, v: Form[K]) => setF((prev) => ({ ...prev, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      const body = bodyOf(f, editing);
      return (editing ? eventExportApi.update(editing.id, body) : eventExportApi.create(body)).then((r) => r.data);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["event-export"] });
      onDone();
    },
  });
  const webhook = f.kind === "webhook";
  const noOrgs = multi && !f.allOrgs && f.orgIds.length === 0;
  const headerDropped = !!editing?.has_header_value && !!editing.config.header_name && !f.headerName.trim() && !f.clearHeader;

  return (
    <section aria-labelledby="siem-form-title" className={SECTION}>
      <h2 id="siem-form-title" className="mb-3 text-lg font-bold text-on-surface">
        {editing ? t("siem.form.editTitle", { name: editing.name }) : t("siem.form.newTitle")}
      </h2>
      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); if (!noOrgs) save.mutate(); }}>
        <Field label={t("siem.form.kind")}>
          <select aria-label={t("siem.form.kind")} className={SELECT} value={f.kind} disabled={!!editing}
            onChange={(e) => setF({ ...f, kind: e.target.value as DestinationKind, format: "json" })}>
            <option value="webhook">{t("siem.kinds.webhook")}</option>
            <option value="syslog">{t("siem.kinds.syslog")}</option>
          </select>
        </Field>
        <Field label={t("siem.form.name")}>
          <Input aria-label={t("siem.form.name")} value={f.name} required maxLength={80} onChange={(e) => set("name", e.target.value)} />
        </Field>

        {webhook ? (
          <>
            <Field label={t("siem.form.url")} wide>
              <Input aria-label={t("siem.form.url")} value={f.url} required={!editing} type="url"
                placeholder={editing ? t("siem.form.keepUrl", { url: editing.config.url }) : "https://…"}
                onChange={(e) => set("url", e.target.value)} />
              <span className="block text-xs text-on-surface-variant">{t("siem.form.urlHint")}</span>
            </Field>
            <Field label={t("siem.form.format")}>
              <select aria-label={t("siem.form.format")} className={SELECT} value={f.format} onChange={(e) => set("format", e.target.value)}>
                <option value="json">{t("siem.formats.json")}</option>
                <option value="ndjson">{t("siem.formats.ndjson")}</option>
              </select>
            </Field>
            <Field label={t("siem.form.headerName")}>
              <Input aria-label={t("siem.form.headerName")} value={f.headerName} placeholder="Authorization"
                onChange={(e) => set("headerName", e.target.value)} />
              {headerDropped && <span role="status" className="block text-xs text-warning">{t("siem.form.headerDropped")}</span>}
            </Field>
            <Field label={t("siem.form.headerValue")}>
              <Input aria-label={t("siem.form.headerValue")} type="password" autoComplete="off" value={f.headerValue}
                placeholder={editing?.has_header_value ? t("siem.form.keepSecret") : "Bearer …"}
                onChange={(e) => set("headerValue", e.target.value)} />
              {editing?.has_header_value && (
                <Check label={t("siem.form.clearHeader")} checked={f.clearHeader} onChange={(v) => set("clearHeader", v)} />
              )}
            </Field>
            <Field label={t("siem.form.hmacSecret")}>
              <Input aria-label={t("siem.form.hmacSecret")} type="password" autoComplete="off" value={f.hmacSecret}
                placeholder={editing?.has_hmac_secret ? t("siem.form.keepSecret") : undefined}
                onChange={(e) => set("hmacSecret", e.target.value)} />
              {editing?.has_hmac_secret && (
                <Check label={t("siem.form.clearHmac")} checked={f.clearHmac} onChange={(v) => set("clearHmac", v)} />
              )}
            </Field>
          </>
        ) : (
          <>
            <Field label={t("siem.form.host")}>
              <Input aria-label={t("siem.form.host")} value={f.host} required onChange={(e) => set("host", e.target.value)} />
            </Field>
            <Field label={t("siem.form.port")}>
              <Input aria-label={t("siem.form.port")} value={f.port} required type="number" min={1} max={65535}
                onChange={(e) => set("port", e.target.value)} />
            </Field>
            <Field label={t("siem.form.transport")}>
              <select aria-label={t("siem.form.transport")} className={SELECT} value={f.transport}
                onChange={(e) => set("transport", e.target.value as SyslogConfig["transport"])}>
                <option value="udp">UDP</option>
                <option value="tcp">TCP</option>
                <option value="tls">{t("siem.transports.tls")}</option>
              </select>
            </Field>
            <Field label={t("siem.form.format")}>
              <select aria-label={t("siem.form.format")} className={SELECT} value={f.format} onChange={(e) => set("format", e.target.value)}>
                <option value="json">{t("siem.formats.json")}</option>
                <option value="cef">{t("siem.formats.cef")}</option>
              </select>
            </Field>
            <Field label={t("siem.form.facility")}>
              <Input aria-label={t("siem.form.facility")} value={f.facility} type="number" min={0} max={23}
                onChange={(e) => set("facility", e.target.value)} />
            </Field>
            {f.transport === "tls" && (
              <Field label={t("siem.form.caPem")} wide>
                <textarea aria-label={t("siem.form.caPem")} className="min-h-24 w-full rounded-m3-md border bg-surface p-2 font-mono text-xs"
                  value={f.caPem} placeholder="-----BEGIN CERTIFICATE-----" onChange={(e) => set("caPem", e.target.value)} />
              </Field>
            )}
          </>
        )}

        <fieldset className="space-y-2 sm:col-span-2">
          <legend className="text-sm font-semibold text-on-surface">{t("siem.form.filters")}</legend>
          <Field label={t("siem.form.prefixes")} wide>
            <Input aria-label={t("siem.form.prefixes")} value={f.prefixes} placeholder="device., auth."
              onChange={(e) => set("prefixes", e.target.value)} />
            <span className="block text-xs text-on-surface-variant">{t("siem.form.prefixesHint")}</span>
          </Field>
          {multi && (
            <div className="space-y-1">
              <Check label={t("siem.form.allOrgs")} checked={f.allOrgs} onChange={(v) => set("allOrgs", v)} />
              {!f.allOrgs && (
                <div className="flex flex-wrap gap-3 pl-6">
                  {orgs.map((o) => (
                    <Check key={o.id} label={o.name} checked={f.orgIds.includes(o.id)}
                      onChange={(v) => set("orgIds", v ? [...f.orgIds, o.id] : f.orgIds.filter((x) => x !== o.id))} />
                  ))}
                </div>
              )}
              {noOrgs && (
                <p role="alert" className="pl-6 text-xs text-danger">{t("siem.form.noOrgs")}</p>
              )}
            </div>
          )}
          <Check label={t("siem.form.connectionEvents")} checked={f.connectionEvents} onChange={(v) => set("connectionEvents", v)} />
          <Check label={t("siem.form.enabled")} checked={f.enabled} onChange={(v) => set("enabled", v)} />
        </fieldset>

        <div className="flex items-center gap-3 sm:col-span-2">
          <button type="submit" disabled={save.isPending || noOrgs} className="rounded-full bg-primary px-6 py-2 font-bold text-on-primary disabled:opacity-50">
            {editing ? t("siem.form.save") : t("siem.form.create")}
          </button>
          <button type="button" className="rounded-full border px-6 py-2" onClick={onDone}>{t("siem.form.cancel")}</button>
          {save.isError && <span role="alert" className="text-sm text-danger">{reason(save.error) ?? t("siem.form.error")}</span>}
        </div>
      </form>
    </section>
  );
}

function DestinationCard({ d, onEdit, onDelete }: { d: Destination; onEdit: () => void; onDelete: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [result, setResult] = useState<{ ok: boolean; error: string | null } | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["event-export"] });
  const test = useMutation({
    mutationFn: () => eventExportApi.test(d.id).then((r) => r.data),
    onSuccess: (r) => { setResult(r); refresh(); },
    onError: (e) => setResult({ ok: false, error: reason(e) ?? t("siem.actionError") }),
  });
  const toggle = useMutation({ mutationFn: () => eventExportApi.update(d.id, { enabled: !d.enabled }), onSuccess: refresh });
  const state = stateOf(d);
  const target = d.kind === "webhook" ? d.config.url : `${d.config.host}:${d.config.port} (${d.config.transport?.toUpperCase()})`;

  return (
    <li aria-labelledby={`siem-${d.id}`} className={SECTION}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={`siem-${d.id}`} className="text-base font-bold text-on-surface">{d.name}</h3>
        <span className="text-sm text-on-surface-variant">· {t(`siem.kinds.${d.kind}`)}</span>
        <span className={cn(
          "rounded-full px-2.5 py-0.5 text-xs font-bold",
          state === "active" && "bg-success/15 text-success",
          state === "paused" && "bg-surface-2 text-on-surface-variant",
          state === "error" && "bg-danger/15 text-danger",
        )}>
          {t(`siem.state.${state}`)}
        </span>
      </div>
      <p className="mt-1 break-all font-mono text-xs text-on-surface-variant">{target}</p>
      <p className="mt-1 text-xs text-on-surface-variant">
        {d.status.last_success_at ? t("siem.lastSuccess", { when: when(d.status.last_success_at) }) : t("siem.never")}
        {" · "}{t("siem.queued", { count: d.status.queued })}
        {d.status.failed > 0 && <> · {t("siem.failed", { count: d.status.failed })}</>}
        {d.status.dropped > 0 && <> · {t("siem.dropped", { count: d.status.dropped })}</>}
      </p>
      {d.status.last_error && (
        <p className="mt-1 text-xs text-danger">
          {t("siem.lastError", { error: d.status.last_error, when: d.status.last_error_at ? when(d.status.last_error_at) : "" })}
        </p>
      )}
      {result && (
        <p role="status" className={cn("mt-1 text-sm", result.ok ? "text-success" : "text-danger")}>
          {result.ok ? t("siem.testOk") : t("siem.testFailed", { error: result.error ?? "" })}
        </p>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className={BUTTON} disabled={test.isPending} aria-label={t("siem.testAria", { name: d.name })}
          onClick={() => test.mutate()}>
          {test.isPending ? t("siem.testing") : t("siem.test")}
        </button>
        <button type="button" className={BUTTON} aria-label={t("siem.editAria", { name: d.name })} onClick={onEdit}>
          {t("siem.edit")}
        </button>
        <button type="button" className={BUTTON} disabled={toggle.isPending} onClick={() => toggle.mutate()}>
          {d.enabled ? t("siem.pause") : t("siem.resume")}
        </button>
        <button type="button" className={cn(BUTTON, "text-danger")} aria-label={t("siem.deleteAria", { name: d.name })} onClick={onDelete}>
          {t("siem.delete")}
        </button>
      </div>
    </li>
  );
}

/** Ajustes del sistema → Exportar eventos (SIEM): docs/SIEM.md. */
export function SiemPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["event-export"],
    queryFn: () => eventExportApi.list().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const [editing, setEditing] = useState<Destination | null>(null);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<Destination | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => eventExportApi.remove(id),
    onSuccess: () => { setDeleting(null); qc.invalidateQueries({ queryKey: ["event-export"] }); },
  });
  const items = list.data ?? [];
  const formOpen = creating || editing !== null;

  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("siem.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("siem.intro")}</p>
        <a href={DOCS} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 text-sm font-semibold text-primary underline-offset-2 hover:underline">
          {t("siem.docs")} <ExternalLink className="size-3.5" aria-hidden />
        </a>
      </header>

      <QueryState query={list}>
        {items.length === 0 ? (
          <p className="text-sm text-on-surface-variant">{t("siem.empty")}</p>
        ) : (
          <ul className="space-y-3" aria-label={t("siem.listLabel")}>
            {items.map((d) => (
              <DestinationCard key={d.id} d={d} onEdit={() => { setCreating(false); setEditing(d); }} onDelete={() => setDeleting(d)} />
            ))}
          </ul>
        )}
      </QueryState>

      {formOpen ? (
        <DestinationForm key={editing?.id ?? "new"} editing={editing} onDone={() => { setEditing(null); setCreating(false); }} />
      ) : (
        <button type="button" className="rounded-full bg-primary px-6 py-2 font-bold text-on-primary" onClick={() => setCreating(true)}>
          {t("siem.add")}
        </button>
      )}

      <ConfirmDialog
        open={deleting !== null}
        danger
        busy={remove.isPending}
        title={t("siem.deleteTitle", { name: deleting?.name ?? "" })}
        body={t("siem.deleteBody", { count: deleting?.status.queued ?? 0 })}
        action={t("siem.delete")}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
        onCancel={() => setDeleting(null)}
      />
    </div>
  );
}
