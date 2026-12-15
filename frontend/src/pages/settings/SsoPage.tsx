import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Check, Copy, KeyRound, LogIn, PlugZap, ShieldCheck } from "lucide-react";
import { systemApi, type SsoSettings, type SsoUpdate } from "@/api/system";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { QueryState } from "@/components/ui/page-state";
import { useToast } from "@/components/ui/toast";
import { errorDetail } from "@/lib/roles";
import { ScimProvisioning } from "./ScimProvisioning";

// ─── Settings → Sign-in: OpenID Connect and the MFA requirement ───────────────

const SECTION = "rounded-m3-xl border border-outline-variant bg-surface-1 p-6";
const FIELD = "min-h-11";

function OidcForm({ settings }: { settings: SsoSettings }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToast();
  const [enabled, setEnabled] = useState(settings.oidc_enabled);
  const [issuer, setIssuer] = useState(settings.oidc_issuer ?? "");
  const [clientId, setClientId] = useState(settings.oidc_client_id ?? "");
  const [secret, setSecret] = useState("");
  const [clearSecret, setClearSecret] = useState(false);
  const [label, setLabel] = useState(settings.oidc_button_label ?? "");
  const [autoprovision, setAutoprovision] = useState(settings.oidc_client_autoprovision ?? true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setEnabled(settings.oidc_enabled);
    setIssuer(settings.oidc_issuer ?? "");
    setClientId(settings.oidc_client_id ?? "");
    setLabel(settings.oidc_button_label ?? "");
    setAutoprovision(settings.oidc_client_autoprovision ?? true);
    // Only the OIDC fields: toggling the MFA requirement must not wipe unsaved edits here.
  }, [settings.oidc_enabled, settings.oidc_issuer, settings.oidc_client_id, settings.oidc_button_label,
      settings.oidc_client_autoprovision]);

  const save = useMutation({
    mutationFn: () => {
      const body: SsoUpdate = {
        oidc_enabled: enabled,
        oidc_issuer: issuer.trim() || null,
        oidc_client_id: clientId.trim() || null,
        oidc_button_label: label.trim() || null,
        oidc_client_autoprovision: autoprovision,
      };
      // Write-only secret: send it only when typed (new value) or explicitly cleared.
      if (clearSecret) body.oidc_client_secret = "";
      else if (secret) body.oidc_client_secret = secret;
      return systemApi.updateSso(body);
    },
    onSuccess: (res) => {
      setError(null);
      setSecret("");
      setClearSecret(false);
      qc.setQueryData(["sso-settings"], res.data);
      qc.invalidateQueries({ queryKey: ["oidc-info"] });
      toast({ tone: "success", title: t("security.sso.saved") });
    },
    onError: (err) => setError(errorDetail(err) ?? t("security.sso.saveError")),
  });

  const test = useMutation({ mutationFn: () => systemApi.testSso() });

  const copyRedirect = async () => {
    try {
      await navigator.clipboard.writeText(settings.redirect_uri);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked: the URI is selectable */
    }
  };

  return (
    <section className={SECTION} aria-labelledby="sso-oidc-title">
      <header className="mb-4">
        <h3 id="sso-oidc-title" className="flex items-center gap-2 text-lg font-bold text-on-surface">
          <LogIn className="size-5 text-primary" aria-hidden />
          {t("security.sso.oidcTitle")}
        </h3>
        <p className="mt-1 max-w-2xl text-sm text-on-surface-variant">{t("security.sso.oidcHint")}</p>
      </header>

      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="flex min-h-11 items-center gap-3">
          <Switch id="sso-enabled" checked={enabled} onCheckedChange={setEnabled} />
          <Label htmlFor="sso-enabled" className="text-sm font-semibold text-on-surface">
            {t("security.sso.enabled")}
          </Label>
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-1 md:col-span-2">
            <Label htmlFor="sso-issuer">{t("security.sso.issuer")}</Label>
            <Input
              id="sso-issuer"
              type="url"
              value={issuer}
              onChange={(e) => setIssuer(e.target.value)}
              placeholder="https://accounts.example.com"
              aria-describedby="sso-issuer-hint"
              className={FIELD}
            />
            <p id="sso-issuer-hint" className="text-xs text-on-surface-variant">{t("security.sso.issuerHint")}</p>
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-client-id">{t("security.sso.clientId")}</Label>
            <Input id="sso-client-id" value={clientId} onChange={(e) => setClientId(e.target.value)} className={FIELD} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="sso-client-secret">{t("security.sso.clientSecret")}</Label>
            <div className="flex gap-2">
              <Input
                id="sso-client-secret"
                type="password"
                autoComplete="new-password"
                value={secret}
                disabled={clearSecret}
                onChange={(e) => setSecret(e.target.value)}
                placeholder={settings.has_client_secret && !clearSecret ? t("security.sso.secretKept") : ""}
                className={FIELD}
              />
              {settings.has_client_secret && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setClearSecret((v) => !v);
                    setSecret("");
                  }}
                >
                  {clearSecret ? t("security.sso.undoClear") : t("security.sso.secretClear")}
                </Button>
              )}
            </div>
            {clearSecret && <p className="text-xs text-warning">{t("security.sso.secretWillClear")}</p>}
          </div>
          <div className="space-y-1 md:col-span-2">
            <Label htmlFor="sso-label">{t("security.sso.buttonLabel")}</Label>
            <Input
              id="sso-label"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="SSO"
              aria-describedby="sso-label-hint"
              className={FIELD}
            />
            <p id="sso-label-hint" className="text-xs text-on-surface-variant">{t("security.sso.buttonLabelHint")}</p>
          </div>
        </div>

        <div className="space-y-1 rounded-m3-md bg-surface-2 p-3">
          <p id="sso-redirect-label" className="text-xs font-bold text-on-surface">{t("security.sso.redirectUri")}</p>
          <div className="flex items-center gap-2">
            <code
              aria-labelledby="sso-redirect-label"
              className="min-w-0 flex-1 break-all font-mono text-sm text-on-surface select-all"
            >
              {settings.redirect_uri}
            </code>
            <Button type="button" variant="ghost" size="icon" aria-label={t("security.sso.copyRedirect")} onClick={copyRedirect}>
              {copied ? <Check className="size-4 text-success" aria-hidden /> : <Copy className="size-4" aria-hidden />}
            </Button>
          </div>
          <p className="text-xs text-on-surface-variant">{t("security.sso.redirectUriHint")}</p>
        </div>

        <div className="space-y-2 rounded-m3-md border border-outline-variant p-3">
          <p className="text-sm text-on-surface-variant">{t("security.sso.clientHint")}</p>
          <div className="flex min-h-11 items-center gap-3">
            <Switch id="sso-autoprovision" checked={autoprovision} onCheckedChange={setAutoprovision} />
            <Label htmlFor="sso-autoprovision" className="text-sm font-semibold text-on-surface">
              {t("security.sso.autoprovision")}
            </Label>
          </div>
          <p className="text-xs text-on-surface-variant">{t("security.sso.autoprovisionHint")}</p>
        </div>

        {error && <p role="alert" className="rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}

        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={save.isPending}>
            <KeyRound className="size-4" aria-hidden />
            {save.isPending ? t("security.sso.saving") : t("security.sso.save")}
          </Button>
          <Button type="button" variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
            <PlugZap className="size-4" aria-hidden />
            {test.isPending ? t("security.sso.testing") : t("security.sso.test")}
          </Button>
          <span className="text-xs text-on-surface-variant">{t("security.sso.testHint")}</span>
        </div>
        <div aria-live="polite">
          {test.isSuccess && (
            <p role="status" className="rounded-m3-md bg-success/10 px-3 py-2 text-sm text-success">
              {t("security.sso.testOk")}
              {test.data.data.authorization_endpoint && (
                <code className="mt-1 block break-all font-mono text-xs text-on-surface-variant">
                  {test.data.data.authorization_endpoint}
                </code>
              )}
            </p>
          )}
          {test.isError && (
            <p role="alert" className="rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-danger">
              {t("security.sso.testFail", { detail: errorDetail(test.error) ?? String(test.error) })}
            </p>
          )}
        </div>
      </form>
    </section>
  );
}

function MfaRequirement({ settings }: { settings: SsoSettings }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);

  const update = useMutation({
    mutationFn: (on: boolean) => systemApi.updateSso({ mfa_required: on }),
    onSuccess: (res) => {
      setError(null);
      qc.setQueryData(["sso-settings"], res.data);
    },
    // 409: turning it on without your own second factor would lock you out.
    onError: (err) => setError(errorDetail(err) ?? t("security.sso.mfaError")),
  });

  return (
    <section className={SECTION} aria-labelledby="sso-mfa-title">
      <h3 id="sso-mfa-title" className="mb-3 flex items-center gap-2 text-lg font-bold text-on-surface">
        <ShieldCheck className="size-5 text-primary" aria-hidden />
        {t("security.sso.mfaTitle")}
      </h3>
      <div className="flex min-h-11 items-start gap-3">
        <Switch
          id="sso-mfa-required"
          className="mt-0.5"
          checked={settings.mfa_required}
          disabled={update.isPending}
          onCheckedChange={(v) => update.mutate(v)}
          aria-describedby="sso-mfa-hint"
        />
        <div>
          <Label htmlFor="sso-mfa-required" className="text-sm font-semibold text-on-surface">
            {t("security.sso.mfaRequired")}
          </Label>
          <p id="sso-mfa-hint" className="mt-0.5 text-xs text-on-surface-variant">{t("security.sso.mfaRequiredHint")}</p>
        </div>
      </div>
      {error && <p role="alert" className="mt-3 rounded-m3-md bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
    </section>
  );
}

export function SsoPage() {
  const query = useQuery({
    queryKey: ["sso-settings"],
    queryFn: () => systemApi.getSso().then((r) => r.data),
  });

  return (
    <div className="space-y-6 pb-16">
      <QueryState query={query} rows={4}>
        {query.data && (
          <>
            <OidcForm settings={query.data} />
            <MfaRequirement settings={query.data} />
            <ScimProvisioning />
          </>
        )}
      </QueryState>
    </div>
  );
}
