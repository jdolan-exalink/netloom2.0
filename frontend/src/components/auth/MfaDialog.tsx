import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { authApi } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/contexts/AuthContext";
import { errorDetail } from "@/lib/roles";
import { MfaSetup } from "./MfaSetup";

function DisableForm({ onDisabled }: { onDisabled: () => void }) {
  const { t } = useTranslation();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await authApi.mfaDisable(password, code.trim());
      onDisabled();
    } catch (err) {
      setError(errorDetail(err) ?? t("security.mfa.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="flex items-center gap-2 rounded-m3-md bg-success/10 px-3 py-2 text-sm font-semibold text-success">
        <ShieldCheck className="size-4 shrink-0" aria-hidden />
        {t("security.mfa.active")}
      </p>
      <p className="text-sm text-on-surface-variant">{t("security.mfa.disableHint")}</p>
      <div className="space-y-1">
        <Label htmlFor="mfa-disable-password">{t("security.mfa.password")}</Label>
        <Input
          id="mfa-disable-password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="min-h-11"
        />
      </div>
      <div className="space-y-1">
        <Label htmlFor="mfa-disable-code">{t("security.mfa.code")}</Label>
        <Input
          id="mfa-disable-code"
          autoComplete="one-time-code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          className="min-h-11 font-mono"
        />
      </div>
      {error && <p role="alert" className="rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
      <Button type="submit" variant="destructive" disabled={busy || !password || !code.trim()}>
        {busy ? t("security.mfa.disabling") : t("security.mfa.disable")}
      </Button>
    </form>
  );
}

/** "Two-step verification" from the user menu: set it up, or see it's on and turn it off. */
export function MfaDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const { t } = useTranslation();
  const { user, refresh } = useAuth();
  const toast = useToast();

  const finish = async (message: string) => {
    await refresh();
    onOpenChange(false);
    toast({ tone: "success", title: message });
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90dvh] max-w-md overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("security.mfa.title")}</DialogTitle>
          <DialogDescription className="sr-only">{t("security.mfa.intro")}</DialogDescription>
        </DialogHeader>
        {open &&
          (user?.totp_enabled ? (
            <DisableForm onDisabled={() => void finish(t("security.mfa.disabled"))} />
          ) : (
            <MfaSetup onDone={() => void finish(t("security.mfa.enabled"))} />
          ))}
      </DialogContent>
    </Dialog>
  );
}
