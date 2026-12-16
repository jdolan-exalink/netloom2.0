import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { enrollmentApi, type EnrollmentKey } from "@/api/enrollment";
import { groupsApi } from "@/api/networks";
import { cn } from "@/lib/utils";
import { OverlaySelect } from "@/pages/overlays/OverlaySelect";
import { errorText } from "@/pages/sync/errors";

const EXPIRY = [1, 24, 24 * 7, 24 * 30, null] as const;

export type CreatedKey = EnrollmentKey & { key: string };

/**
 * New enrollment key: name, single-use or reusable, approval, expiry, groups and VPN network.
 * Remount it (change its React key) to start over with empty fields.
 */
export function EnrollKeyForm({ onCreated, onCancel }: { onCreated: (k: CreatedKey) => void; onCancel: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [reusable, setReusable] = useState(false);
  const [preapproved, setPreapproved] = useState(true);
  const [maxUses, setMaxUses] = useState<string>("");
  const [expiry, setExpiry] = useState<number | null>(24);
  const [groupIds, setGroupIds] = useState<number[]>([]);
  const [overlayId, setOverlayId] = useState<number | null>(null);
  // OverlaySelect speaks react-hook-form; this form keeps plain state (the select remounts with the form).
  const overlayField: UseFormRegisterReturn = {
    name: "overlay_id",
    onChange: async (e: { target: { value: string } }) => setOverlayId(e.target.value ? Number(e.target.value) : null),
    onBlur: async () => undefined,
    ref: () => undefined,
  };

  const groups = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data) });

  const create = useMutation({
    mutationFn: () =>
      enrollmentApi
        .create({
          name: name.trim(),
          reusable,
          max_uses: reusable && maxUses ? Number(maxUses) : null,
          expires_in_hours: expiry,
          group_ids: groupIds,
          tunnel_mode: "split",
          overlay_id: overlayId,
          preapproved,
        })
        .then((r) => r.data as CreatedKey),
    onSuccess: (k) => {
      qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
      onCreated(k);
    },
  });

  const field = "min-h-11 w-full rounded-m3-md border border-outline bg-surface px-3 text-sm text-on-surface";

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim()) create.mutate();
      }}
    >
      <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
        {t("devices.enroll.name")}
        <input className={field} value={name} onChange={(e) => setName(e.target.value)} placeholder={t("devices.enroll.namePlaceholder")} required maxLength={80} />
      </label>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-sm font-semibold text-on-surface">{t("devices.enroll.usage")}</legend>
        {[false, true].map((r) => (
          <label key={String(r)} className="flex min-h-11 items-start gap-3 rounded-m3-md border border-outline-variant px-3 py-2.5 text-sm">
            <input type="radio" name="reusable" checked={reusable === r} onChange={() => setReusable(r)} className="mt-1" />
            <span>
              <span className="block font-semibold text-on-surface">{t(r ? "devices.enroll.reusable" : "devices.enroll.singleUse")}</span>
              <span className="block text-xs text-on-surface-variant">{t(r ? "devices.enroll.reusableHint" : "devices.enroll.singleUseHint")}</span>
            </span>
          </label>
        ))}
        {reusable && (
          <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
            {t("devices.enroll.maxUses")}
            <input className={field} type="number" min={1} max={10000} value={maxUses} onChange={(e) => setMaxUses(e.target.value)} placeholder={t("devices.enroll.unlimited")} />
          </label>
        )}
      </fieldset>

      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" checked={preapproved} onChange={(e) => setPreapproved(e.target.checked)} className="mt-1" />
        <span>
          <span className="block font-semibold text-on-surface">{t("devices.enroll.preapproved")}</span>
          <span className="block text-xs text-on-surface-variant">{t("devices.enroll.preapprovedHint")}</span>
        </span>
      </label>

      <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
        {t("devices.enroll.expiry")}
        <select className={field} value={expiry ?? "never"} onChange={(e) => setExpiry(e.target.value === "never" ? null : Number(e.target.value))}>
          {EXPIRY.map((h) => (
            <option key={h ?? "never"} value={h ?? "never"}>
              {t(`devices.enroll.expiryOptions.${h ?? "never"}`)}
            </option>
          ))}
        </select>
      </label>

      <fieldset>
        <legend className="mb-1 text-sm font-semibold text-on-surface">{t("devices.enroll.groups")}</legend>
        <p className="mb-2 text-xs text-on-surface-variant">{t("devices.enroll.groupsHint")}</p>
        <div className="flex flex-wrap gap-2">
          {(groups.data ?? []).map((g) => {
            const on = groupIds.includes(g.id);
            return (
              <button
                key={g.id}
                type="button"
                aria-pressed={on}
                onClick={() => setGroupIds((ids) => (on ? ids.filter((x) => x !== g.id) : [...ids, g.id]))}
                className={cn(
                  "min-h-9 rounded-full border px-3 text-xs font-semibold",
                  on ? "border-primary bg-primary/15 text-primary" : "border-outline text-on-surface hover:bg-surface-2",
                )}
              >
                {g.name}
              </button>
            );
          })}
        </div>
      </fieldset>

      <OverlaySelect field={overlayField} id="enroll-overlay" />

      {create.isError && <p role="alert" className="text-sm text-danger">{errorText(create.error)}</p>}

      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
          {t("common.cancel")}
        </button>
        <button type="submit" disabled={!name.trim() || create.isPending} className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60">
          <KeyRound className="size-4" aria-hidden />
          {t("devices.enroll.create")}
        </button>
      </div>
    </form>
  );
}
