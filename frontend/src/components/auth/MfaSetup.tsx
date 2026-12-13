import { Check, Copy, Download, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { authApi } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { errorDetail } from "@/lib/roles";
import type { MfaSetupResponse } from "@/types/auth";

/** The server's QR is an SVG string: shown as an image, never injected as markup. */
export function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

function downloadCodes(codes: string[]) {
  const blob = new Blob([`NetLoom — recovery codes\n\n${codes.join("\n")}\n`], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "netloom-recovery-codes.txt";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/**
 * Turn on TOTP: start → QR + manual key → confirm a code → recovery codes (shown once).
 * Used by the forced setup screen and by the account security dialog.
 */
export function MfaSetup({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation();
  const [setup, setSetup] = useState<MfaSetupResponse | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      setSetup((await authApi.mfaSetup()).data);
    } catch (err) {
      setError(errorDetail(err) ?? t("security.mfa.error"));
    } finally {
      setBusy(false);
    }
  };

  const enable = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = code.replace(/\s/g, "");
    if (!clean) return;
    setBusy(true);
    setError(null);
    try {
      setCodes((await authApi.mfaEnable(clean)).data.recovery_codes);
    } catch (err) {
      setError(errorDetail(err) ?? t("security.mfa.error"));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!codes) return;
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked: download still works */
    }
  };

  const errorBox = error && (
    <p role="alert" className="rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>
  );

  // 3. Recovery codes, once.
  if (codes) {
    return (
      <div className="space-y-4">
        <div className="flex items-start gap-2">
          <ShieldCheck className="mt-0.5 size-5 shrink-0 text-success" aria-hidden />
          <div>
            <h3 className="text-sm font-bold text-on-surface">{t("security.mfa.recoveryTitle")}</h3>
            <p className="mt-0.5 text-sm text-on-surface-variant">{t("security.mfa.recoveryHint")}</p>
          </div>
        </div>
        <ul
          aria-label={t("security.mfa.recoveryList")}
          className="grid grid-cols-2 gap-2 rounded-m3-md border border-outline-variant bg-surface-2 p-3 font-mono text-sm text-on-surface"
        >
          {codes.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" onClick={copy}>
            {copied ? <Check className="size-4" aria-hidden /> : <Copy className="size-4" aria-hidden />}
            {copied ? t("security.mfa.copied") : t("security.mfa.copy")}
          </Button>
          <Button type="button" variant="outline" onClick={() => downloadCodes(codes)}>
            <Download className="size-4" aria-hidden />
            {t("security.mfa.download")}
          </Button>
          <Button type="button" className="ml-auto" onClick={onDone}>
            {t("security.mfa.done")}
          </Button>
        </div>
      </div>
    );
  }

  // 1. Intro.
  if (!setup) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-on-surface-variant">{t("security.mfa.intro")}</p>
        {errorBox}
        <Button type="button" onClick={start} disabled={busy}>
          {busy ? t("security.mfa.starting") : t("security.mfa.start")}
        </Button>
      </div>
    );
  }

  // 2. Scan + confirm.
  return (
    <form onSubmit={enable} className="space-y-4">
      <p className="text-sm text-on-surface-variant">{t("security.mfa.scan")}</p>
      <div className="flex justify-center">
        <img
          src={svgDataUrl(setup.qr_svg)}
          alt={t("security.mfa.qrAlt")}
          width={200}
          height={200}
          className="size-50 rounded-m3-md bg-white p-2"
        />
      </div>
      <div>
        <p className="text-xs text-on-surface-variant">{t("security.mfa.manual")}</p>
        <code className="mt-1 block break-all rounded-m3-sm bg-surface-2 px-3 py-2 font-mono text-sm text-on-surface select-all">
          {setup.secret}
        </code>
      </div>
      <div className="space-y-1">
        <Label htmlFor="mfa-setup-code">{t("security.mfa.codeLabel")}</Label>
        <Input
          id="mfa-setup-code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          autoComplete="one-time-code"
          inputMode="numeric"
          pattern="[0-9 ]*"
          maxLength={7}
          className="min-h-11 font-mono tracking-widest"
          autoFocus
        />
      </div>
      {errorBox}
      <Button type="submit" disabled={busy || !code.trim()}>
        {busy ? t("security.mfa.enabling") : t("security.mfa.enable")}
      </Button>
    </form>
  );
}
