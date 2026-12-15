import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound } from "lucide-react";
import { useState } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { enrollmentApi, installCommand, type AgentPlatform, type EnrollmentKey, type InstallInfo } from "@/api/enrollment";
import { groupsApi } from "@/api/networks";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { OverlaySelect } from "@/pages/overlays/OverlaySelect";
import { errorText } from "@/pages/sync/errors";

const EXPIRY = [1, 24, 24 * 7, 24 * 30, null] as const;

export function CopyBlock({ label, value, multiline = false }: { label: string; value: string; multiline?: boolean }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-bold uppercase tracking-wide text-on-surface-variant">{label}</span>
        <button
          type="button"
          onClick={() => {
            void navigator.clipboard?.writeText(value);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
          className="flex min-h-9 items-center gap-1.5 rounded-full border border-outline px-3 text-xs font-semibold text-on-surface hover:bg-surface-2"
        >
          {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
          {copied ? t("devices.enroll.copied") : t("devices.enroll.copy")}
        </button>
      </div>
      <pre
        aria-label={label}
        className={cn(
          "overflow-x-auto rounded-m3-md bg-surface-dim px-3 py-2.5 font-mono text-xs text-on-surface",
          multiline ? "max-h-64 whitespace-pre" : "whitespace-nowrap",
        )}
      >
        {value}
      </pre>
    </div>
  );
}

type PlatformTab = AgentPlatform | "phone";
const PLATFORMS: PlatformTab[] = ["linux", "windows", "macos", "phone"];
const NO_INFO: InstallInfo = { client_api_url: null, cert_sha256: null, spki_pin: null };
const LABEL: Record<AgentPlatform, string> = {
  linux: "devices.enroll.scriptLabel",
  windows: "devices.enroll.scriptLabelWindows",
  macos: "devices.enroll.scriptLabelMacos",
};
const HINT: Record<AgentPlatform, string> = {
  linux: "devices.enroll.scriptHint",
  windows: "devices.enroll.scriptHintWindows",
  macos: "devices.enroll.scriptHintMacos",
};

/** Install command per operating system; phones get the QR route (there is no mobile agent). */
function InstallTabs({ info, enrollKey }: { info: InstallInfo; enrollKey: string }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<PlatformTab>("linux");
  let command: string | null = null;
  let unsafe = false;
  if (tab !== "phone") {
    try {
      command = installCommand(tab, info, enrollKey, window.location.hostname);
    } catch {
      unsafe = true;
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <div role="tablist" aria-label={t("devices.enroll.platformsLabel")} className="flex flex-wrap gap-2">
        {PLATFORMS.map((p) => (
          <button
            key={p}
            type="button"
            role="tab"
            id={`enroll-tab-${p}`}
            aria-selected={tab === p}
            aria-controls="enroll-tabpanel"
            onClick={() => setTab(p)}
            className={cn(
              "min-h-9 rounded-full border px-4 text-xs font-semibold",
              tab === p ? "border-primary bg-primary/15 text-primary" : "border-outline text-on-surface hover:bg-surface-2",
            )}
          >
            {t(`devices.enroll.platforms.${p}`)}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="enroll-tabpanel" aria-labelledby={`enroll-tab-${tab}`} className="flex flex-col gap-2">
        {tab === "phone" ? (
          <p className="rounded-m3-md border border-outline-variant px-4 py-3 text-sm text-on-surface">{t("devices.enroll.phoneHint")}</p>
        ) : unsafe || command === null ? (
          <p role="alert" className="text-sm text-danger">{t("devices.enroll.unsafeValues")}</p>
        ) : (
          <>
            <CopyBlock label={t(LABEL[tab])} value={command} multiline />
            <p className="text-xs text-on-surface-variant">{t(HINT[tab])}</p>
            {tab !== "linux" && <p className="text-xs text-on-surface-variant">{t("devices.enroll.hubOnlyNote")}</p>}
          </>
        )}
      </div>
    </div>
  );
}

function statusTone(s: EnrollmentKey["status"]) {
  return s === "active" ? "bg-success/15 text-success" : "bg-surface-2 text-on-surface-variant";
}

export function EnrollDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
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
  const [created, setCreated] = useState<{ key: string; name: string } | null>(null);
  const [toRevoke, setToRevoke] = useState<EnrollmentKey | null>(null);

  const keys = useQuery({ queryKey: ["enrollment-keys"], queryFn: () => enrollmentApi.list().then((r) => r.data), enabled: open });
  const groups = useQuery({ queryKey: ["groups"], queryFn: () => groupsApi.list().then((r) => r.data), enabled: open });
  const info = useQuery({ queryKey: ["enrollment-install-info"], queryFn: () => enrollmentApi.installInfo().then((r) => r.data), enabled: open });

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
        .then((r) => r.data),
    onSuccess: (k) => {
      setCreated({ key: k.key, name: k.name });
      qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: number) => enrollmentApi.revoke(id),
    onSuccess: () => {
      setToRevoke(null);
      qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
    },
  });

  const reset = () => {
    setCreated(null);
    setName("");
    setReusable(false);
    setMaxUses("");
    setExpiry(24);
    setGroupIds([]);
    setOverlayId(null);
    create.reset();
  };
  const close = () => {
    reset();
    onClose();
  };

  const field = "min-h-11 w-full rounded-m3-md border border-outline bg-surface px-3 text-sm text-on-surface";

  return (
    <Dialog open={open} onOpenChange={(v) => !v && close()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("devices.enroll.title")}</DialogTitle>
          <DialogDescription>{t("devices.enroll.intro")}</DialogDescription>
        </DialogHeader>

        {created ? (
          <div className="flex flex-col gap-4">
            <p role="status" className="rounded-m3-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
              {t("devices.enroll.onceWarning")}
            </p>
            <CopyBlock label={t("devices.enroll.keyLabel")} value={created.key} />
            <InstallTabs info={info.data ?? NO_INFO} enrollKey={created.key} />
            {info.data && !info.data.client_api_url && (
              <p className="text-xs text-danger">{t("devices.enroll.noEndpoint")}</p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={reset} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
                {t("devices.enroll.another")}
              </button>
              <button type="button" onClick={close} className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary">
                {t("devices.enroll.done")}
              </button>
            </div>
          </div>
        ) : (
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
              <button type="button" onClick={close} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
                {t("common.cancel")}
              </button>
              <button type="submit" disabled={!name.trim() || create.isPending} className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60">
                <KeyRound className="size-4" aria-hidden />
                {t("devices.enroll.create")}
              </button>
            </div>
          </form>
        )}

        <section aria-labelledby="enroll-keys-title" className="mt-2 border-t border-outline-variant pt-4">
          <h3 id="enroll-keys-title" className="mb-2 text-sm font-bold text-on-surface">{t("devices.enroll.existing")}</h3>
          {(keys.data ?? []).length === 0 ? (
            <p className="text-xs text-on-surface-variant">{t("devices.enroll.none")}</p>
          ) : (
            <ul className="flex flex-col divide-y divide-outline-variant">
              {keys.data!.map((k) => (
                <li key={k.id} className="flex items-center gap-3 py-2 text-sm">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-semibold text-on-surface">{k.name}</span>
                    <span className="block font-mono text-xs text-on-surface-variant">
                      {k.key_prefix}… · {t("devices.enroll.usesCount", { uses: k.uses, max: k.max_uses ?? "∞" })}
                      {k.overlay_name ? ` · ${t("devices.enroll.overlayTag", { name: k.overlay_name })}` : ""}
                    </span>
                  </span>
                  <span className={cn("rounded-full px-2.5 py-1 text-xs font-bold", statusTone(k.status))}>
                    {t(`devices.enroll.status.${k.status}`)}
                  </span>
                  {k.status === "active" && (
                    <button
                      type="button"
                      onClick={() => setToRevoke(k)}
                      className="min-h-9 rounded-full px-3 text-xs font-semibold text-danger hover:bg-danger/10"
                    >
                      {t("devices.enroll.revoke")}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        <ConfirmDialog
          open={toRevoke !== null}
          danger
          busy={revoke.isPending}
          title={t("devices.enroll.revokeTitle", { name: toRevoke?.name ?? "" })}
          body={t("devices.enroll.revokeBody")}
          action={t("devices.enroll.revoke")}
          onCancel={() => setToRevoke(null)}
          onConfirm={() => toRevoke && revoke.mutate(toRevoke.id)}
        />
      </DialogContent>
    </Dialog>
  );
}
