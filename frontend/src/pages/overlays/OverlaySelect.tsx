import { useQuery } from "@tanstack/react-query";
import type { UseFormRegisterReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { overlaysApi } from "@/api/overlays";
import { Label } from "@/components/ui/label";

/** VPN network picker for new devices and sites. Hidden while only the default network exists. */
export function OverlaySelect({ field, id = "overlay-select" }: { field: UseFormRegisterReturn; id?: string }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["overlays"], queryFn: () => overlaysApi.list().then((r) => r.data), retry: false });
  const overlays = (q.data?.overlays ?? []).filter((o) => o.enabled);
  if (!overlays.length) return null;
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{t("overlays.select.label")}</Label>
      <p className="text-xs text-on-surface-variant">{t("overlays.select.hint")}</p>
      <select id={id} className="flex h-9 w-full rounded-md border border-outline-variant bg-surface-dim px-3 py-1 text-sm" {...field}>
        <option value="">{t("overlays.select.default", { subnet: q.data?.default?.subnet ?? "" })}</option>
        {overlays.map((o) => (
          <option key={o.id} value={o.id}>{o.name} ({o.subnet})</option>
        ))}
      </select>
    </div>
  );
}

/** Small tag for devices that live in an extra VPN network. */
export function OverlayBadge({ name }: { name?: string | null }) {
  const { t } = useTranslation();
  if (!name) return null;
  return (
    <span
      className="mt-0.5 inline-flex max-w-[150px] truncate rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-semibold text-primary"
      title={t("overlays.badgeTitle", { name })}
    >
      {name}
    </span>
  );
}
