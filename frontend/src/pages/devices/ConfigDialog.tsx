import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Check, Download, Router, Server } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { peersApi } from "@/api/peers";
import { cn } from "@/lib/utils";
import type { Peer } from "@/types/peer";
import { copyPeerCommands, downloadPeerConfigFile } from "./legacyDialogs";

type CopyTarget = "mikrotik" | "opnsense";

/** The API answers with `{"detail": …}`; show that instead of a generic "could not copy". */
function detailOf(err: unknown, fallback: string): string {
  const raw = err instanceof Error ? err.message : String(err ?? "");
  try {
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === "object" && "detail" in parsed) {
      const detail = (parsed as { detail: unknown }).detail;
      if (typeof detail === "string" && detail) return detail;
    }
  } catch {
    /* not a JSON body */
  }
  return raw && !raw.startsWith("HTTP ") ? raw : fallback;
}

interface OptionProps {
  icon: typeof Download;
  title: string;
  hint: string;
  label: string;
  done: boolean;
  busy: boolean;
  onClick: () => void;
}

/**
 * One delivery method: what it is, how to use it and the single action that runs it.
 * The explanation lives with the action so the screen reads top to bottom without a legend.
 */
function Option({ icon: Icon, title, hint, label, done, busy, onClick }: OptionProps) {
  return (
    <div className="rounded-m3-lg border border-outline-variant bg-surface p-3.5">
      <div className="flex items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-m3-md bg-primary/10 text-primary">
          <Icon className="size-4" aria-hidden />
        </span>
        <div className="min-w-0">
          <p className="text-sm font-bold text-on-surface">{title}</p>
          <p className="mt-1 text-xs leading-relaxed text-on-surface-variant">{hint}</p>
        </div>
      </div>
      <button
        type="button"
        onClick={onClick}
        disabled={busy}
        className={cn(
          "mt-3 flex min-h-10 w-full items-center justify-center gap-2 rounded-full text-sm font-bold transition-colors focus-visible:ring-2 focus-visible:ring-primary focus-visible:outline-none disabled:opacity-60",
          done ? "bg-success/15 text-success" : "border border-outline-variant text-on-surface hover:bg-surface-2",
        )}
      >
        {done ? <Check className="size-4" aria-hidden /> : <Icon className="size-4" aria-hidden />}
        {label}
      </button>
    </div>
  );
}

/**
 * Single popup behind the download button of a device: scan the QR, download the .conf
 * for the WireGuard client or copy the command that installs it on a MikroTik / OPNsense.
 */
export function ConfigDialog({
  peer,
  open,
  onOpenChange,
}: {
  peer: Peer | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const [qrSrc, setQrSrc] = useState<string | null>(null);
  const [qrLoading, setQrLoading] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<CopyTarget | "conf" | null>(null);
  const [done, setDone] = useState<CopyTarget | "conf" | null>(null);

  const isSite = peer?.peer_type === "branch_office";
  const showQr = !!peer && !isSite;

  useEffect(() => {
    if (!peer || !open || !showQr) return;
    let cancelled = false;
    let url: string | null = null;
    setQrLoading(true);
    setError("");
    setQrSrc(null);

    fetch(peersApi.qrcodeUrl(peer.id), { credentials: "include" })
      .then(async (res) => {
        if (!res.ok) throw new Error(await res.text());
        return res.blob();
      })
      .then((blob) => {
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setQrSrc(url);
        setQrLoading(false);
      })
      .catch(() => {
        if (cancelled) return;
        setError(t("devices.delivery.qrFailed"));
        setQrLoading(false);
      });

    return () => {
      cancelled = true;
      if (url && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(url);
    };
  }, [peer?.id, open, showQr]);

  if (!peer) return null;

  const finish = (key: CopyTarget | "conf") => {
    setDone(key);
    window.setTimeout(() => setDone((cur) => (cur === key ? null : cur)), 3000);
  };

  const download = async () => {
    setError("");
    setBusy("conf");
    try {
      await downloadPeerConfigFile(peer, "standard");
      finish("conf");
    } catch (err) {
      setError(detailOf(err, t("devices.delivery.downloadFailed")));
    } finally {
      setBusy(null);
    }
  };

  const copy = async (target: CopyTarget) => {
    setError("");
    setBusy(target);
    try {
      const ok = await copyPeerCommands(peer, target);
      if (ok) finish(target);
      else setError(t("devices.delivery.copyFailed"));
    } catch (err) {
      setError(detailOf(err, t("devices.delivery.copyFailed")));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("devices.delivery.title", { name: peer.name })}</DialogTitle>
          <DialogDescription>{t("devices.delivery.description")}</DialogDescription>
        </DialogHeader>

        <div className={cn("grid gap-4", showQr && "sm:grid-cols-[190px_minmax(0,1fr)]")}>
          {showQr && (
            <div className="flex flex-col gap-2.5">
              <div className="rounded-m3-lg border border-outline-variant bg-surface p-3">
                {qrLoading && (
                  <div className="flex aspect-square items-center justify-center rounded-m3-md bg-surface-2 px-3 text-center text-xs text-muted-fg">
                    {t("devices.delivery.qrLoading")}
                  </div>
                )}
                {qrSrc && (
                  <img
                    src={qrSrc}
                    alt={t("devices.delivery.qrAlt", { name: peer.name })}
                    className="aspect-square w-full rounded-m3-md bg-white p-1"
                  />
                )}
              </div>
              <p className="text-xs leading-relaxed text-on-surface-variant">
                <span className="block font-bold text-on-surface">{t("devices.delivery.qrTitle")}</span>
                {t("devices.delivery.qrHint")}
              </p>
            </div>
          )}

          <div className="flex flex-col gap-2.5">
            <Option
              icon={Download}
              title={t("devices.delivery.conf.title")}
              hint={t("devices.delivery.conf.hint")}
              label={done === "conf" ? t("devices.delivery.downloaded") : t("devices.delivery.conf.action")}
              done={done === "conf"}
              busy={busy === "conf"}
              onClick={() => void download()}
            />
            <Option
              icon={Router}
              title={t("devices.delivery.mikrotik.title")}
              hint={t("devices.delivery.mikrotik.hint")}
              label={done === "mikrotik" ? t("devices.delivery.copied") : t("devices.delivery.mikrotik.action")}
              done={done === "mikrotik"}
              busy={busy === "mikrotik"}
              onClick={() => void copy("mikrotik")}
            />
            {/* Same command, two modes: a site installs a router (tunnel, routes and NAT),
                a client installs a roadwarrior tunnel. */}
            <Option
              icon={Server}
              title={t(`devices.delivery.opnsense.${isSite ? "router" : "roadwarrior"}.title`)}
              hint={t(`devices.delivery.opnsense.${isSite ? "router" : "roadwarrior"}.hint`)}
              label={done === "opnsense" ? t("devices.delivery.copied") : t("devices.delivery.opnsense.action")}
              done={done === "opnsense"}
              busy={busy === "opnsense"}
              onClick={() => void copy("opnsense")}
            />
          </div>
        </div>

        {error && (
          <p role="alert" className="rounded-m3-md border border-danger/30 bg-danger/5 px-4 py-3 text-sm text-danger">
            {error}
          </p>
        )}
        {isSite && <p className="text-xs text-muted-fg">{t("devices.delivery.siteNote")}</p>}
      </DialogContent>
    </Dialog>
  );
}
