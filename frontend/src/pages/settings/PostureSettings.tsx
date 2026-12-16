import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ShieldAlert } from "lucide-react";
import { systemApi, type PostureSettings as Settings, type PostureUpdate } from "@/api/system";
import { Input } from "@/components/ui/input";

export const PLATFORMS: { key: string; label: string }[] = [
  { key: "windows", label: "Windows" },
  { key: "macos", label: "macOS" },
  { key: "linux", label: "Linux" },
  { key: "android", label: "Android" },
  { key: "ios", label: "iOS" },
];

/** The yes/no requirements, shared with the per-rule checks (same meaning). */
export const REQUIREMENTS = ["disk_encryption", "antivirus", "firewall", "managed"] as const;
export const requirementLabelKey = (key: (typeof REQUIREMENTS)[number]) =>
  `settings.posture.${key === "disk_encryption" ? "disk" : key}`;

/** Acceso → Postura: requirements for people's devices and what failing means. */
export function PostureSettings() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const query = useQuery({ queryKey: ["posture-settings"], queryFn: () => systemApi.getPosture().then((r) => r.data) });
  const [form, setForm] = useState<Required<PostureUpdate> | null>(null);

  useEffect(() => {
    const d = query.data;
    if (!d) return;
    setForm({
      mode: d.mode, disk_encryption: d.disk_encryption, antivirus: d.antivirus, firewall: d.firewall,
      managed: !!d.managed, min_os: Object.fromEntries(PLATFORMS.map((p) => [p.key, d.min_os[p.key] ?? ""])),
    });
  }, [query.data]);

  const save = useMutation({
    mutationFn: (body: PostureUpdate) => systemApi.updatePosture(body).then((r) => r.data),
    onSuccess: (data: Settings) => {
      qc.setQueryData(["posture-settings"], data);
      qc.invalidateQueries({ queryKey: ["peers"] });
    },
  });

  if (!query.data || !form) return null;
  const d = query.data;
  const set = (patch: Partial<Required<PostureUpdate>>) => setForm({ ...form, ...patch });

  return (
    <section aria-labelledby="posture-title" className="bg-surface-1 rounded-xl p-8 border border-outline-variant/10 space-y-5">
      <div>
        <h2 id="posture-title" className="flex items-center gap-2 text-lg font-bold text-on-surface">
          <ShieldAlert className="size-5" aria-hidden /> {t("settings.posture.title")}
        </h2>
        <p className="mt-1 text-sm text-on-surface-variant">{t("settings.posture.desc")}</p>
        <p className="mt-2 rounded-m3-md bg-warning/10 px-3 py-2 text-xs text-on-surface">{t("settings.posture.selfReport")}</p>
      </div>

      <fieldset className="space-y-2">
        <legend className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">{t("settings.posture.mode")}</legend>
        {(["warn", "enforce"] as const).map((mode) => (
          <div key={mode} className="flex min-h-11 items-start gap-3">
            <input
              id={`posture-mode-${mode}`}
              type="radio"
              name="posture-mode"
              className="mt-1"
              checked={form.mode === mode}
              onChange={() => set({ mode })}
              aria-describedby={`posture-mode-${mode}-desc`}
            />
            <span>
              <label htmlFor={`posture-mode-${mode}`} className="block cursor-pointer text-sm font-semibold text-on-surface">
                {t(`settings.posture.${mode}`)}
              </label>
              <span id={`posture-mode-${mode}-desc`} className="block text-xs text-on-surface-variant">
                {t(`settings.posture.${mode}Desc`)}
              </span>
            </span>
          </div>
        ))}
      </fieldset>

      <fieldset className="space-y-2">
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
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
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

      <p className="text-sm text-on-surface-variant">
        {t("settings.posture.counts", d.counts)} {t("settings.posture.wouldQuarantine", { count: d.would_quarantine })}
      </p>

      <div className="flex items-center gap-4">
        <button
          type="button"
          disabled={save.isPending}
          onClick={() => save.mutate(form)}
          className="rounded-full bg-primary px-8 py-3 font-bold text-on-primary disabled:opacity-50"
        >
          {t("settings.posture.save")}
        </button>
        {save.isSuccess && <span className="text-sm text-on-surface-variant">{t("settings.posture.saved")}</span>}
        {save.isError && <span role="alert" className="text-sm text-danger">{t("settings.posture.saveError")}</span>}
      </div>

    </section>
  );
}
