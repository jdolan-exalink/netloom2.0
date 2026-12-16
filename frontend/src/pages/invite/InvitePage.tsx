import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { CheckCircle2, Loader2, LogIn, MailX, Network } from "lucide-react";
import { inviteSsoUrl, publicInviteApi } from "@/api/invitations";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { LanguageToggle } from "@/components/ui/language-toggle";
import { errorDetail } from "@/lib/roles";
import { AppDownloadsLink } from "@/pages/downloads/shared";

const KNOWN_ERRORS = [
  "invitation_not_found", "invitation_expired", "invitation_revoked", "invitation_accepted",
  "email_taken", "username_taken", "password_mismatch", "sso_email_mismatch", "sso_email_unverified",
  "sso_identity_linked",
];

/** ``?sso_error=`` comes from the URL: only known codes are shown, never the text itself. */
export function ssoErrorText(t: TFunction, code: string | null): string | null {
  if (!code) return null;
  return KNOWN_ERRORS.includes(code) ? t(`invitations.accept.errors.${code}`) : t("invitations.accept.errors.ssoGeneric");
}

/** Server error code (or text) → a sentence for the person. */
export function inviteErrorText(t: TFunction, err: unknown | string | null | undefined): string | null {
  if (!err) return null;
  if (typeof err !== "string" && (err as { response?: { status?: number } })?.response?.status === 429) {
    return t("invitations.accept.errors.tooMany");
  }
  const code = typeof err === "string" ? err : errorDetail(err);
  if (code && KNOWN_ERRORS.includes(code)) return t(`invitations.accept.errors.${code}`);
  return t("invitations.accept.errors.generic", { message: code ?? (err as Error)?.message ?? "" });
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="relative flex min-h-dvh items-center justify-center bg-surface px-4 py-10">
      <div className="absolute right-4 top-4"><LanguageToggle /></div>
      <main className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-3">
          <div className="flex size-11 items-center justify-center rounded-xl kinetic-gradient">
            <Network className="size-6 text-on-primary-container" aria-hidden />
          </div>
          <span className="text-2xl font-black tracking-tighter text-on-surface">NETLoom</span>
        </div>
        <div className="rounded-xl border border-outline-variant/30 bg-surface-1 p-7 shadow-sm">{children}</div>
      </main>
    </div>
  );
}

/** /invite/done: after accepting with SSO as a VPN-only person. */
export function InviteDonePage() {
  const { t } = useTranslation();
  return (
    <Shell>
      <Done text={t("invitations.accept.doneVpnSso")} />
    </Shell>
  );
}

function Done({ text }: { text: string }) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3 text-center">
      <CheckCircle2 className="mx-auto size-10 text-success" aria-hidden />
      <h1 className="text-xl font-bold text-on-surface">{t("invitations.accept.doneTitle")}</h1>
      <p className="text-sm text-on-surface-variant">{text}</p>
      <AppDownloadsLink />
    </div>
  );
}

/** /invite/:token — public: accept an invitation with a password or SSO. */
export function InvitePage() {
  const { t } = useTranslation();
  const { token = "" } = useParams();
  const [params] = useSearchParams();
  const ssoError = params.get("sso_error");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [doneAs, setDoneAs] = useState<string | null>(null);

  const summary = useQuery({
    queryKey: ["invite", token],
    queryFn: () => publicInviteApi.get(token).then((r) => r.data),
    retry: false,
    staleTime: Infinity,
  });

  useEffect(() => {
    if (summary.data && !username) setUsername(summary.data.suggested_username);
  }, [summary.data, username]);

  const accept = useMutation({
    mutationFn: () => publicInviteApi.accept(token, { username: username.trim(), password, password_confirm: confirm }).then((r) => r.data),
    onSuccess: (data) => {
      if (data.dashboard) window.location.assign("/");  // full load: the session cookies are set
      else setDoneAs(data.username);
    },
  });

  if (doneAs) {
    return <Shell><Done text={t("invitations.accept.doneVpn", { username: doneAs })} /></Shell>;
  }

  if (summary.isLoading) {
    return (
      <Shell>
        <p className="flex items-center justify-center gap-2 text-sm text-on-surface-variant">
          <Loader2 className="size-4 animate-spin" aria-hidden /> {t("invitations.accept.loading")}
        </p>
      </Shell>
    );
  }

  if (summary.isError || !summary.data) {
    return (
      <Shell>
        <div className="space-y-3 text-center">
          <MailX className="mx-auto size-10 text-danger" aria-hidden />
          <h1 className="text-xl font-bold text-on-surface">{t("invitations.accept.deadTitle")}</h1>
          <p role="alert" className="text-sm text-on-surface">{inviteErrorText(t, summary.error)}</p>
          <p className="text-sm text-on-surface-variant">{t("invitations.accept.deadHelp")}</p>
          <Link to="/login" className="inline-block text-sm font-semibold text-primary hover:underline">
            {t("invitations.accept.toLogin")}
          </Link>
        </div>
      </Shell>
    );
  }

  const inv = summary.data;
  const usernameError = username.trim().length < 3
    ? t("invitations.accept.errors.min3")
    : !/^[a-zA-Z0-9_-]+$/.test(username.trim()) ? t("invitations.accept.errors.usernameChars") : null;
  const passwordError = password.length < 8 ? t("invitations.accept.errors.min8") : null;
  const confirmError = confirm !== password ? t("invitations.accept.errors.password_mismatch") : null;
  const valid = !usernameError && !passwordError && !confirmError;
  const expires = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(inv.expires_at) ? inv.expires_at : `${inv.expires_at}Z`);

  return (
    <Shell>
      <h1 className="text-xl font-bold text-on-surface">{t("invitations.accept.title", { org: inv.org_name })}</h1>
      <p className="mt-1 text-sm text-on-surface-variant">
        {t("invitations.accept.subtitle", { role: t(`invitations.roles.${inv.role}`), email: inv.email })}
      </p>
      <p className="mt-1 text-xs text-on-surface-variant">{t("invitations.accept.expires", { date: expires.toLocaleString() })}</p>

      {ssoError && (
        <p role="alert" className="mt-4 rounded-md border border-danger/20 bg-danger/5 px-3 py-2 text-sm text-danger">
          {ssoErrorText(t, ssoError)}
        </p>
      )}

      {inv.sso_enabled && (
        <div className="mt-5 space-y-4">
          {/* A real navigation: the provider round-trip is a full-page redirect. */}
          <a
            href={inviteSsoUrl(token)}
            className="flex min-h-11 w-full items-center justify-center gap-2 rounded-lg border border-outline-variant/50 bg-surface px-4 text-sm font-bold text-on-surface hover:bg-surface-2"
          >
            <LogIn className="size-4" aria-hidden />
            {t("invitations.accept.sso", { label: inv.sso_label || "SSO" })}
          </a>
          <div className="flex items-center gap-3 text-[11px] uppercase tracking-widest text-on-surface-variant">
            <span className="h-px flex-1 bg-outline-variant/40" />
            {t("invitations.accept.or")}
            <span className="h-px flex-1 bg-outline-variant/40" />
          </div>
        </div>
      )}

      <form
        className="mt-5 space-y-4"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          setTouched(true);
          if (valid) accept.mutate();
        }}
      >
        <div>
          <Label htmlFor="invite-username">{t("invitations.accept.username")}</Label>
          <Input id="invite-username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} className="mt-1" />
          <p className="mt-1 text-xs text-on-surface-variant">{t("invitations.accept.usernameHint")}</p>
          {touched && usernameError && <p className="mt-1 text-xs text-danger">{usernameError}</p>}
        </div>
        <div>
          <Label htmlFor="invite-password">{t("invitations.accept.password")}</Label>
          <Input id="invite-password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} className="mt-1" />
          {touched && passwordError && <p className="mt-1 text-xs text-danger">{passwordError}</p>}
        </div>
        <div>
          <Label htmlFor="invite-password-confirm">{t("invitations.accept.passwordConfirm")}</Label>
          <Input id="invite-password-confirm" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} className="mt-1" />
          {touched && !passwordError && confirmError && <p className="mt-1 text-xs text-danger">{confirmError}</p>}
        </div>
        {accept.isError && <p role="alert" className="text-sm text-danger">{inviteErrorText(t, accept.error)}</p>}
        <Button type="submit" className="w-full" disabled={accept.isPending}>
          {accept.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />}
          {t("invitations.accept.submit")}
        </Button>
      </form>
    </Shell>
  );
}
