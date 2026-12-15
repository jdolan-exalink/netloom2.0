import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { systemApi, type DeviceIntegration, type DeviceIntegrationProvider } from "@/api/system";
import { Input } from "@/components/ui/input";

/** Non-secret fields each provider needs, in the order they are asked. */
const FIELDS: Record<DeviceIntegrationProvider, string[]> = {
  intune: ["tenant_id", "client_id"],
  crowdstrike: ["base_url", "client_id"],
  sentinelone: ["base_url"],
  webhook: [],
};
const PROVIDERS = Object.keys(FIELDS) as DeviceIntegrationProvider[];

/** The server's reason (FastAPI `detail`: text, or a 422 list), else null. */
function reason(err: unknown): string | null {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => String((d as { msg?: string }).msg ?? "").replace(/^Value error, /, "")).join(". ");
  return null;
}

/** Settings → Server → Device security → MDM / EDR (docs/MDM-EDR.md). */
export function DeviceIntegrations() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["device-integrations"], queryFn: () => systemApi.listDeviceIntegrations().then((r) => r.data) });
  const [provider, setProvider] = useState<DeviceIntegrationProvider>("intune");
  const [name, setName] = useState("");
  const [config, setConfig] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [editing, setEditing] = useState<DeviceIntegration | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const reset = () => {
    setEditing(null);
    setName("");
    setConfig({});
    setSecret("");
  };
  const startEdit = (i: DeviceIntegration) => {
    setEditing(i);
    setProvider(i.provider);
    setName(i.name);
    setConfig({ ...i.config });
    setSecret("");
    setToken(null);
  };
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["device-integrations"] });
    qc.invalidateQueries({ queryKey: ["peers"] });
  };

  const create = useMutation({
    mutationFn: () => {
      const cfg = Object.fromEntries(FIELDS[provider].map((k) => [k, (config[k] ?? "").trim()]));
      if (editing) {
        const body = secret ? { name: name.trim(), config: cfg, secret } : { name: name.trim(), config: cfg };
        return systemApi.updateDeviceIntegration(editing.id, body).then((r) => r.data);
      }
      const body = provider === "webhook"
        ? { provider, name: name.trim(), config: cfg }
        : { provider, name: name.trim(), config: cfg, secret };
      return systemApi.createDeviceIntegration(body).then((r) => r.data);
    },
    onSuccess: (data) => {
      setToken(editing ? null : data.token ?? null);
      reset();
      refresh();
    },
  });
  const onAction = { onSuccess: () => { setActionError(null); refresh(); }, onError: (e: unknown) => setActionError(reason(e) ?? t("mdm.actionError")) };
  const sync = useMutation({ mutationFn: (id: number) => systemApi.syncDeviceIntegration(id), ...onAction });
  const toggle = useMutation({
    mutationFn: (i: DeviceIntegration) => systemApi.updateDeviceIntegration(i.id, { enabled: !i.enabled }),
    ...onAction,
  });
  const remove = useMutation({ mutationFn: (id: number) => systemApi.deleteDeviceIntegration(id), ...onAction });
  const rotate = useMutation({
    mutationFn: (id: number) => systemApi.rotateDeviceIntegrationToken(id).then((r) => r.data.token),
    onSuccess: (tok) => { setActionError(null); setToken(tok); },
    onError: (e: unknown) => setActionError(reason(e) ?? t("mdm.actionError")),
  });

  const pushUrl = `${window.location.origin}/api/v1/device-compliance`;
  const items = list.data ?? [];

  return (
    <div className="space-y-4 border-t border-outline-variant/20 pt-5" aria-labelledby="mdm-title">
      <div>
        <h3 id="mdm-title" className="text-base font-bold text-on-surface">{t("mdm.title")}</h3>
        <p className="mt-1 text-sm text-on-surface-variant">{t("mdm.desc")}</p>
      </div>

      {items.length > 0 && (
        <ul className="space-y-2">
          {items.map((i) => (
            <li key={i.id} className="rounded-m3-md border border-outline-variant/30 p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-on-surface">{i.name}</span>
                <span className="text-on-surface-variant">· {t(`mdm.providers.${i.provider}`)}</span>
                {!i.enabled && <span className="text-on-surface-variant">· {t("mdm.disabled")}</span>}
              </div>
              <p className="text-xs text-on-surface-variant">
                {t("mdm.devices", { count: i.device_count })}
                {i.last_sync_at ? ` · ${t("mdm.lastSync", { when: new Date(i.last_sync_at + (i.last_sync_at.endsWith("Z") ? "" : "Z")).toLocaleString() })}` : ` · ${t("mdm.never")}`}
              </p>
              {i.last_error && <p role="alert" className="mt-1 text-xs text-danger">{i.last_error}</p>}
              <div className="mt-2 flex flex-wrap gap-2">
                {i.provider !== "webhook" ? (
                  <button type="button" className="rounded-full border px-3 py-1 text-xs" disabled={sync.isPending}
                    aria-label={t("mdm.syncAria", { name: i.name })} onClick={() => sync.mutate(i.id)}>
                    {t("mdm.sync")}
                  </button>
                ) : (
                  <button type="button" className="rounded-full border px-3 py-1 text-xs"
                    aria-label={t("mdm.rotateAria", { name: i.name })}
                    onClick={() => window.confirm(t("mdm.rotateConfirm", { name: i.name })) && rotate.mutate(i.id)}>
                    {t("mdm.rotate")}
                  </button>
                )}
                <button type="button" className="rounded-full border px-3 py-1 text-xs"
                  aria-label={t("mdm.editAria", { name: i.name })} onClick={() => startEdit(i)}>
                  {t("mdm.edit")}
                </button>
                <button type="button" className="rounded-full border px-3 py-1 text-xs"
                  onClick={() => (i.enabled ? window.confirm(t("mdm.pauseConfirm", { name: i.name })) : true) && toggle.mutate(i)}>
                  {i.enabled ? t("mdm.disable") : t("mdm.enable")}
                </button>
                <button type="button" className="rounded-full border px-3 py-1 text-xs text-danger"
                  aria-label={t("mdm.deleteAria", { name: i.name })}
                  onClick={() => window.confirm(t("mdm.deleteConfirm", { name: i.name })) && remove.mutate(i.id)}>
                  {t("mdm.delete")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {actionError && <p role="alert" className="text-sm text-danger">{actionError}</p>}
      {token && (
        <div className="rounded-m3-md bg-warning/10 p-3 text-sm text-on-surface">
          <p>{t("mdm.tokenOnce")}</p>
          <code className="mt-1 block break-all font-mono text-xs">{token}</code>
          <p className="mt-2 text-xs">{t("mdm.pushHow")} <code className="font-mono">POST {pushUrl}</code></p>
        </div>
      )}

      <form className="grid gap-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
        <label className="space-y-1 text-sm text-on-surface">
          <span className="block">{t("mdm.provider")}</span>
          <select aria-label={t("mdm.provider")} className="h-10 w-full rounded-m3-md border bg-surface px-2" value={provider}
            disabled={!!editing}
            onChange={(e) => { setProvider(e.target.value as DeviceIntegrationProvider); setConfig({}); }}>
            {PROVIDERS.map((p) => <option key={p} value={p}>{t(`mdm.providers.${p}`)}</option>)}
          </select>
        </label>
        <label className="space-y-1 text-sm text-on-surface">
          <span className="block">{t("mdm.name")}</span>
          <Input aria-label={t("mdm.name")} value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} />
        </label>
        {FIELDS[provider].map((k) => (
          <label key={k} className="space-y-1 text-sm text-on-surface">
            <span className="block">{t(`mdm.fields.${k}`)}</span>
            <Input aria-label={t(`mdm.fields.${k}`)} value={config[k] ?? ""} required
              placeholder={k === "base_url" ? t(`mdm.placeholders.${provider}`) : undefined}
              onChange={(e) => setConfig({ ...config, [k]: e.target.value })} />
          </label>
        ))}
        {provider !== "webhook" && (
          <label className="space-y-1 text-sm text-on-surface">
            <span className="block">{t(`mdm.secret.${provider}`)}</span>
            <Input aria-label={t(`mdm.secret.${provider}`)} type="password" autoComplete="off" value={secret}
              required={!editing} placeholder={editing ? t("mdm.keepSecret") : undefined}
              onChange={(e) => setSecret(e.target.value)} />
          </label>
        )}
        <p className="text-xs text-on-surface-variant sm:col-span-2">{t(`mdm.help.${provider}`)}</p>
        <div className="sm:col-span-2 flex items-center gap-3">
          <button type="submit" disabled={create.isPending} className="rounded-full bg-primary px-6 py-2 font-bold text-on-primary disabled:opacity-50">
            {editing ? t("mdm.saveEdit") : t("mdm.add")}
          </button>
          {editing && (
            <button type="button" className="rounded-full border px-6 py-2" onClick={reset}>{t("mdm.cancelEdit")}</button>
          )}
          {create.isError && <span role="alert" className="text-sm text-danger">{reason(create.error) ?? t("mdm.addError")}</span>}
        </div>
      </form>
    </div>
  );
}
