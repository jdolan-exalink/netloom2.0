import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { RefreshCw } from "lucide-react";
import { systemApi, type DirectorySyncResult } from "@/api/system";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

function when(iso: string): string {
  return new Date(iso.endsWith("Z") ? iso : `${iso}Z`).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
}

/** Settings → Active Directory → Sync: people, groups and deactivations without waiting for a login. */
export function DirectorySync() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["directory-sync"], queryFn: () => systemApi.getDirectorySync().then((r) => r.data) });
  const [every, setEvery] = useState("60");
  useEffect(() => {
    if (query.data) setEvery(String(query.data.interval_minutes));
  }, [query.data]);
  const refresh = () => qc.invalidateQueries({ queryKey: ["directory-sync"] });
  const update = useMutation({
    mutationFn: (body: { enabled?: boolean; interval_minutes?: number }) => systemApi.updateDirectorySync(body),
    onSuccess: refresh,
  });
  const run = useMutation({ mutationFn: () => systemApi.runDirectorySync().then((r) => r.data), onSuccess: refresh });

  const d = query.data;
  if (!d) return null;
  const last: DirectorySyncResult | null = run.data ?? d.last_result;

  return (
    <section aria-labelledby="dir-sync-title" className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10 space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 id="dir-sync-title" className="text-lg font-bold text-on-surface">{t("settings.directorySync.title")}</h2>
          <p className="mt-1 text-sm text-on-surface-variant">{t("settings.directorySync.desc")}</p>
        </div>
        <Switch
          checked={d.enabled}
          disabled={update.isPending}
          onCheckedChange={(v) => update.mutate({ enabled: v })}
          aria-label={t("settings.directorySync.enable")}
        />
      </div>

      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          update.mutate({ interval_minutes: parseInt(every, 10) });
        }}
      >
        <label className="space-y-1 text-sm text-on-surface">
          <span className="block">{t("settings.directorySync.every")}</span>
          <Input type="number" min={15} max={1440} className="w-32" value={every} onChange={(e) => setEvery(e.target.value)} />
        </label>
        <button type="submit" className="rounded-full border border-outline-variant px-4 py-2 text-sm font-semibold">
          {t("settings.directorySync.saveEvery")}
        </button>
        <button
          type="button"
          disabled={run.isPending}
          onClick={() => run.mutate()}
          className="inline-flex items-center gap-2 rounded-full bg-primary px-4 py-2 text-sm font-bold text-on-primary disabled:opacity-50"
        >
          <RefreshCw className="size-4" aria-hidden /> {t("settings.directorySync.runNow")}
        </button>
      </form>
      {update.isError && <p className="text-xs text-danger">{t("settings.directorySync.saveError")}</p>}
      {run.isError && <p role="alert" className="text-xs text-danger">{t("settings.directorySync.runError")}</p>}

      {last && (
        last.error ? (
          <p role="alert" className="rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-on-surface">
            {when(last.at)} · {last.error}
          </p>
        ) : (
          <p className="text-sm text-on-surface-variant">
            {t("settings.directorySync.last", { when: when(last.at) })}{" "}
            {t("settings.directorySync.summary", { created: last.created, updated: last.updated, disabled: last.disabled, enabled: last.enabled })}
          </p>
        )
      )}
      <p className="text-xs text-on-surface-variant">{t("settings.directorySync.rules")}</p>
    </section>
  );
}
