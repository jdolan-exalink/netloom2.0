import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { flowLogsApi } from "@/api/flow-logs";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/** Sistema → Servidor: switch, retention and collector status for flow logs (docs/FLOW-LOGS.md). */
export function FlowLogsSettings() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { data } = useQuery({
    queryKey: ["flow-log-settings"],
    queryFn: () => flowLogsApi.getSettings().then((r) => r.data),
    refetchInterval: 15_000,
  });
  const [enabled, setEnabled] = useState(false);
  const [days, setDays] = useState("7");
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (data && !dirty) {
      setEnabled(data.enabled);
      setDays(String(data.retention_days));
    }
  }, [data, dirty]);

  const save = useMutation({
    mutationFn: () => flowLogsApi.updateSettings({ enabled, retention_days: Number(days) }),
    onSuccess: (res) => {
      qc.setQueryData(["flow-log-settings"], res.data);
      setDirty(false);
    },
  });
  const daysValid = /^\d+$/.test(days) && Number(days) >= 1 && Number(days) <= 90;

  return (
    <div className="space-y-3 rounded-m3-lg border border-outline-variant p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="text-sm font-bold text-on-surface">{t("flows.settings.label")}</div>
          <p className="mt-0.5 text-xs text-on-surface-variant">{t("flows.settings.desc")}</p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-label={t("flows.settings.label")}
          onClick={() => { setEnabled(!enabled); setDirty(true); }}
          className={cn("relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition-colors", enabled ? "bg-primary" : "bg-surface-3")}
        >
          <span className={cn("inline-block size-5 rounded-full bg-white transition-transform", enabled ? "translate-x-6" : "translate-x-1")} />
        </button>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("flows.settings.retention")}
          <Input className="w-24" inputMode="numeric" value={days} aria-invalid={!daysValid}
            onChange={(e) => { setDays(e.target.value.replace(/\D/g, "")); setDirty(true); }} />
        </label>
        <Button size="sm" disabled={!dirty || !daysValid || save.isPending} onClick={() => save.mutate()}>
          {t("flows.settings.save")}
        </Button>
      </div>
      {data && (
        <p className={cn("text-xs", data.last_error ? "text-danger" : "text-on-surface-variant")}>
          {data.running ? t("flows.settings.running") : t("flows.settings.stopped")}
          {data.last_error ? ` · ${t("flows.settings.lastError", { error: data.last_error })}` : ""}
        </p>
      )}
    </div>
  );
}
