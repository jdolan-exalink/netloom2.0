import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { TimerReset } from "lucide-react";
import { systemApi, type SessionExpirySettings as Settings } from "@/api/system";
import { Input } from "@/components/ui/input";
import { SwitchRow } from "@/pages/settings/MeshSwitch";

const MIN_DAYS = 1;
const MAX_DAYS = 180;
const DEFAULT_DAYS = 30;

/** Acceso → Postura: people's devices lose access N days after the last sign-in from them. */
export function SessionExpirySettings() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["session-expiry"], queryFn: () => systemApi.getSessionExpiry().then((r) => r.data) });
  const [on, setOn] = useState(false);
  const [days, setDays] = useState(String(DEFAULT_DAYS));

  useEffect(() => {
    if (!query.data) return;
    setOn(query.data.days !== null);
    setDays(String(query.data.days ?? DEFAULT_DAYS));
  }, [query.data]);

  const n = Number(days);
  const valid = Number.isInteger(n) && n >= MIN_DAYS && n <= MAX_DAYS;
  const saved = query.data?.days ?? null;
  const previewing = on && valid && n !== saved;
  const preview = useQuery({
    queryKey: ["session-expiry", "preview", n],
    queryFn: () => systemApi.getSessionExpiry(n).then((r) => r.data),
    enabled: previewing,
  });

  const save = useMutation({
    mutationFn: (value: number | null) => systemApi.updateSessionExpiry(value).then((r) => r.data),
    onSuccess: (data: Settings) => {
      qc.setQueryData(["session-expiry"], data);
      qc.invalidateQueries({ queryKey: ["peers"] });
    },
  });

  if (!query.data) return null;
  const d = query.data;

  return (
    <section aria-labelledby="session-expiry-title" className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10 space-y-5">
      <div>
        <h2 id="session-expiry-title" className="flex items-center gap-2 text-lg font-bold text-on-surface">
          <TimerReset className="size-5" aria-hidden /> {t("settings.sessionExpiry.title")}
        </h2>
        <p className="mt-1 text-sm text-on-surface-variant">{t("settings.sessionExpiry.desc")}</p>
      </div>

      <SwitchRow label={t("settings.sessionExpiry.label")} desc={t("settings.sessionExpiry.labelDesc")} value={on} onChange={setOn} />

      {on && (
        <label className="block max-w-xs space-y-1 text-sm text-on-surface">
          <span className="block">{t("settings.sessionExpiry.days")}</span>
          <Input
            type="number"
            min={MIN_DAYS}
            max={MAX_DAYS}
            aria-label={t("settings.sessionExpiry.days")}
            aria-invalid={!valid}
            value={days}
            onChange={(e) => setDays(e.target.value)}
          />
          {!valid && <span role="alert" className="block text-xs text-danger">{t("settings.sessionExpiry.range", { min: MIN_DAYS, max: MAX_DAYS })}</span>}
        </label>
      )}

      <p className="text-sm text-on-surface-variant">
        {previewing && preview.data
          ? t("settings.sessionExpiry.wouldExpire", { count: preview.data.would_expire, days: n })
          : saved !== null && on
            ? t("settings.sessionExpiry.expired", { count: d.expired })
            : t("settings.sessionExpiry.devices", { count: d.devices })}
      </p>
      <p className="text-xs text-on-surface-variant">{t("settings.sessionExpiry.notes")}</p>

      <div className="flex items-center gap-4">
        <button
          type="button"
          disabled={save.isPending || (on && !valid)}
          onClick={() => save.mutate(on ? n : null)}
          className="rounded-full bg-primary px-8 py-3 font-bold text-on-primary disabled:opacity-50"
        >
          {t("settings.sessionExpiry.save")}
        </button>
        {save.isSuccess && <span className="text-sm text-on-surface-variant">{t("settings.sessionExpiry.saved")}</span>}
        {save.isError && <span role="alert" className="text-sm text-danger">{t("settings.sessionExpiry.saveError")}</span>}
      </div>
    </section>
  );
}
