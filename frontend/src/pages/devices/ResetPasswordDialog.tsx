import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { isAxiosError } from "axios";
import { KeyRound, ShieldAlert } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { usersApi } from "@/api/users";
import type { Peer } from "@/types/peer";

/**
 * Admin reset of the local account that owns a device: sessions are revoked and the
 * person is asked for a new password on the next login.
 */
export function ResetPasswordDialog({
  peer,
  open,
  onOpenChange,
}: {
  peer: Peer | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const owner = peer?.owner ?? null;

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  const users = useQuery({
    queryKey: ["users", "search", owner],
    queryFn: () => usersApi.list({ search: owner ?? "" }).then((r) => r.data),
    enabled: open && !!owner,
  });
  const account = (users.data ?? []).find((u) => u.username === owner) ?? null;
  const externalDirectory = account?.auth_source === "ad";

  useEffect(() => {
    if (!open) return;
    setPassword("");
    setConfirm("");
    setError("");
    setDone(false);
  }, [open, peer?.id]);

  const submit = async () => {
    setError("");
    if (password.length < 8) {
      setError(t("devices.resetPassword.tooShort"));
      return;
    }
    if (password !== confirm) {
      setError(t("devices.resetPassword.mismatch"));
      return;
    }
    if (!account) {
      setError(t("devices.resetPassword.notFound"));
      return;
    }
    setBusy(true);
    try {
      await usersApi.resetPassword(account.id, password);
      setDone(true);
    } catch (err) {
      setError(isAxiosError(err) ? String(err.response?.data?.detail ?? err.message) : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (!peer) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("devices.resetPassword.title", { name: owner ?? peer.name })}</DialogTitle>
          <DialogDescription>{t("devices.resetPassword.description")}</DialogDescription>
        </DialogHeader>

        {done ? (
          <div className="rounded-m3-md border border-success/30 bg-success/5 px-4 py-3">
            <p className="text-sm font-bold text-success">{t("devices.resetPassword.done")}</p>
            <p className="mt-1 text-xs text-on-surface-variant">{t("devices.resetPassword.doneHint")}</p>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-3 rounded-m3-md bg-surface-2 px-3 py-2.5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary/15 text-primary">
                <KeyRound className="size-4" aria-hidden />
              </span>
              <span className="min-w-0">
                <span className="block truncate text-sm font-bold text-on-surface">{owner ?? "—"}</span>
                <span className="block truncate text-xs text-muted-fg">{peer.name}</span>
              </span>
            </div>

            {users.isLoading && (
              <p className="text-sm text-muted-fg">{t("devices.resetPassword.looking")}</p>
            )}
            {!users.isLoading && !account && (
              <p className="rounded-m3-md bg-surface-2 px-3 py-2.5 text-sm text-on-surface-variant">
                {t("devices.resetPassword.notFound")}
              </p>
            )}
            {externalDirectory && (
              <p className="flex items-start gap-2 rounded-m3-md border border-warning/30 bg-warning/5 px-3 py-2.5 text-xs text-warning">
                <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
                {t("devices.resetPassword.external")}
              </p>
            )}

            <div>
              <Label htmlFor="reset-password" className="text-xs font-semibold">
                {t("devices.resetPassword.new")}
              </Label>
              <Input
                id="reset-password"
                type="password"
                autoComplete="new-password"
                className="mt-1"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            <div>
              <Label htmlFor="reset-password-confirm" className="text-xs font-semibold">
                {t("devices.resetPassword.confirm")}
              </Label>
              <Input
                id="reset-password-confirm"
                type="password"
                autoComplete="new-password"
                className="mt-1"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
              />
            </div>

            {error && (
              <p role="alert" className="text-sm text-danger">
                {error}
              </p>
            )}
          </div>
        )}

        <DialogFooter>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
          >
            {done ? t("devices.resetPassword.close") : t("devices.confirm.cancel")}
          </button>
          {!done && (
            <button
              type="button"
              onClick={() => void submit()}
              disabled={busy || !account || externalDirectory}
              className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
            >
              {busy ? t("devices.resetPassword.saving") : t("devices.resetPassword.save")}
            </button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
