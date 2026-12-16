import { useMutation, useQueryClient } from "@tanstack/react-query";
import { QrCode } from "lucide-react";
import QRCode from "qrcode";
import { useEffect, useState } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import { useTranslation } from "react-i18next";
import { enrollmentApi, type EnrollmentQrCreated } from "@/api/enrollment";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { OverlaySelect } from "@/pages/overlays/OverlaySelect";
import { errorText } from "@/pages/sync/errors";
import { CopyBlock } from "@/pages/enrollment/InstallTabs";

export const QR_EXPIRY_HOURS = [1, 24, 24 * 7, 24 * 30] as const;

/** The QR is drawn here, in the browser: the key never leaves the page for an image service. */
export function QrImage({ value, label }: { value: string; label: string }) {
  const [svg, setSvg] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    QRCode.toString(value, { type: "svg", errorCorrectionLevel: "M", margin: 2 })
      .then((s) => alive && setSvg(s))
      .catch(() => alive && setSvg(null));
    return () => {
      alive = false;
    };
  }, [value]);
  if (!svg) return <div className="size-64 animate-pulse rounded-m3-md bg-surface-2" aria-hidden />;
  return (
    <img
      src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`}
      alt={label}
      width={256}
      height={256}
      className="size-64 rounded-m3-md bg-white p-2"
    />
  );
}

/** Single-use, expiring enrollment key shown as a QR for the NetLoom mobile app (plus a copyable link). */
export function QrEnrollDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState<number>(24);
  const [overlayId, setOverlayId] = useState<number | null>(null);
  const [created, setCreated] = useState<EnrollmentQrCreated | null>(null);
  const overlayField: UseFormRegisterReturn = {
    name: "overlay_id",
    onChange: async (e: { target: { value: string } }) => setOverlayId(e.target.value ? Number(e.target.value) : null),
    onBlur: async () => undefined,
    ref: () => undefined,
  };

  const create = useMutation({
    mutationFn: () =>
      enrollmentApi
        .createQr({ name: name.trim() || t("qrEnroll.defaultName"), expires_in_hours: expiry, overlay_id: overlayId })
        .then((r) => r.data),
    onSuccess: (k) => {
      setCreated(k);
      qc.invalidateQueries({ queryKey: ["enrollment-keys"] });
    },
  });

  const reset = () => {
    setCreated(null);
    setName("");
    setExpiry(24);
    setOverlayId(null);
    create.reset();
  };
  const close = () => {
    reset();
    onClose();
  };

  const field = "min-h-11 w-full rounded-m3-md border border-outline bg-surface px-3 text-sm text-on-surface";
  const expiresAt = created?.expires_at
    ? new Date(created.expires_at.endsWith("Z") ? created.expires_at : `${created.expires_at}Z`).toLocaleString(i18n.language)
    : "";

  return (
    <Dialog open={open} onOpenChange={(v) => !v && close()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("qrEnroll.title")}</DialogTitle>
          <DialogDescription>{t("qrEnroll.intro")}</DialogDescription>
        </DialogHeader>

        {created ? (
          <div className="flex flex-col gap-4">
            <div className="flex justify-center">
              <QrImage value={created.uri} label={t("qrEnroll.qrAlt")} />
            </div>
            <p role="status" className="rounded-m3-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
              {t("qrEnroll.onceWarning", { date: expiresAt })}
            </p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
              <dt className="font-semibold text-on-surface-variant">{t("qrEnroll.server")}</dt>
              <dd className="font-mono text-on-surface">{created.server}</dd>
              <dt className="font-semibold text-on-surface-variant">{t("qrEnroll.network")}</dt>
              <dd className="text-on-surface">{created.net || t("qrEnroll.defaultNetwork")}</dd>
              <dt className="font-semibold text-on-surface-variant">{t("qrEnroll.fingerprint")}</dt>
              <dd className="break-all font-mono text-on-surface">{created.fingerprint}</dd>
            </dl>
            <CopyBlock label={t("qrEnroll.linkLabel")} value={created.uri} />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={reset} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
                {t("qrEnroll.another")}
              </button>
              <button type="button" onClick={close} className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary">
                {t("qrEnroll.done")}
              </button>
            </div>
          </div>
        ) : (
          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
              {t("qrEnroll.name")}
              <input className={field} value={name} onChange={(e) => setName(e.target.value)} placeholder={t("qrEnroll.defaultName")} maxLength={80} />
            </label>
            <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
              {t("qrEnroll.expiry")}
              <select className={field} value={expiry} onChange={(e) => setExpiry(Number(e.target.value))}>
                {QR_EXPIRY_HOURS.map((h) => (
                  <option key={h} value={h}>
                    {t(`devices.enroll.expiryOptions.${h}`)}
                  </option>
                ))}
              </select>
            </label>
            <OverlaySelect field={overlayField} id="qr-enroll-overlay" />
            <p className="text-xs text-on-surface-variant">{t("qrEnroll.singleUseHint")}</p>

            {create.isError && <p role="alert" className="text-sm text-danger">{errorText(create.error)}</p>}

            <div className="flex justify-end gap-2">
              <button type="button" onClick={close} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
                {t("common.cancel")}
              </button>
              <button type="submit" disabled={create.isPending} className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60">
                <QrCode className="size-4" aria-hidden />
                {t("qrEnroll.create")}
              </button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
