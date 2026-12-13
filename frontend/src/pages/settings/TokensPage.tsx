import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Download, KeyRound, Plus, Terminal } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CLI_DOWNLOAD_PATH, cliSnippet, tokensApi, type ApiToken } from "@/api/tokens";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState, ErrorState, LoadingRows } from "@/components/ui/page-state";
import { cn } from "@/lib/utils";
import { errorText } from "@/pages/sync/errors";

const EXPIRY_DAYS = [30, 90, 365, null] as const;

/** The API sends naive UTC timestamps; read them as UTC. */
function formatDate(value: string | null, never: string): string {
  if (!value) return never;
  const iso = /[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`;
  return new Date(iso).toLocaleString();
}

function CopyBlock({ label, value, multiline = false }: { label: string; value: string; multiline?: boolean }) {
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
          {copied ? t("tokens.copied") : t("tokens.copy")}
        </button>
      </div>
      <pre
        aria-label={label}
        className={cn(
          "overflow-x-auto rounded-m3-md bg-surface-dim px-3 py-2.5 font-mono text-xs text-on-surface",
          multiline ? "whitespace-pre" : "whitespace-nowrap",
        )}
      >
        {value}
      </pre>
    </div>
  );
}

function statusTone(s: ApiToken["status"]) {
  return s === "active" ? "bg-success/15 text-success" : "bg-surface-2 text-on-surface-variant";
}

function CreateTokenDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [days, setDays] = useState<number | null>(90);
  const [created, setCreated] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: () => tokensApi.create({ name: name.trim(), expires_in_days: days }).then((r) => r.data),
    onSuccess: (tok) => {
      setCreated(tok.token);
      qc.invalidateQueries({ queryKey: ["api-tokens"] });
    },
  });

  const close = () => {
    // The plain token lives only in this component's state: closing forgets it for good.
    setCreated(null);
    setName("");
    setDays(90);
    create.reset();
    onClose();
  };

  const field = "min-h-11 w-full rounded-m3-md border border-outline bg-surface px-3 text-sm text-on-surface";

  return (
    <Dialog open={open} onOpenChange={(v) => !v && close()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("tokens.create.title")}</DialogTitle>
          <DialogDescription>{t("tokens.create.intro")}</DialogDescription>
        </DialogHeader>

        {created ? (
          <div className="flex flex-col gap-4">
            <p role="status" className="rounded-m3-md border border-warning/40 bg-warning/10 px-4 py-3 text-sm text-on-surface">
              {t("tokens.create.onceWarning")}
            </p>
            <CopyBlock label={t("tokens.create.tokenLabel")} value={created} />
            <CopyBlock label={t("tokens.cli.snippetLabel")} value={cliSnippet(window.location.origin, created)} multiline />
            <div className="flex justify-end">
              <button type="button" onClick={close} className="min-h-11 rounded-full bg-primary px-5 text-sm font-bold text-on-primary">
                {t("tokens.create.done")}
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
              {t("tokens.create.name")}
              <input
                className={field}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={t("tokens.create.namePlaceholder")}
                required
                maxLength={80}
              />
            </label>
            <label className="flex flex-col gap-1.5 text-sm font-semibold text-on-surface">
              {t("tokens.create.expiry")}
              <select
                className={field}
                value={days ?? "never"}
                onChange={(e) => setDays(e.target.value === "never" ? null : Number(e.target.value))}
              >
                {EXPIRY_DAYS.map((d) => (
                  <option key={d ?? "never"} value={d ?? "never"}>
                    {t(`tokens.create.expiryOptions.${d ?? "never"}`)}
                  </option>
                ))}
              </select>
            </label>

            {create.isError && <p role="alert" className="text-sm text-danger">{errorText(create.error)}</p>}

            <div className="flex justify-end gap-2">
              <button type="button" onClick={close} className="min-h-11 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2">
                {t("common.cancel")}
              </button>
              <button
                type="submit"
                disabled={!name.trim() || create.isPending}
                className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
              >
                <KeyRound className="size-4" aria-hidden />
                {t("tokens.create.submit")}
              </button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

// ─── API tokens ──────────────────────────────────────────────────────────────

export function TokensPage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);
  const [toRevoke, setToRevoke] = useState<ApiToken | null>(null);

  const tokens = useQuery({ queryKey: ["api-tokens"], queryFn: () => tokensApi.list().then((r) => r.data) });
  const revoke = useMutation({
    mutationFn: (id: number) => tokensApi.revoke(id),
    onSuccess: () => {
      setToRevoke(null);
      qc.invalidateQueries({ queryKey: ["api-tokens"] });
    },
  });

  const never = t("tokens.never");

  return (
    <div className="space-y-6 pb-16">
      <section aria-labelledby="tokens-title" className="rounded-xl border border-outline-variant/10 bg-surface-1 p-6 md:p-8">
        <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 id="tokens-title" className="flex items-center gap-2 text-xl font-bold text-on-surface">
              <KeyRound className="text-primary" aria-hidden />
              {t("tokens.title")}
            </h3>
            <p className="mt-1 max-w-prose text-sm text-on-surface-variant">{t("tokens.intro")}</p>
          </div>
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary"
          >
            <Plus className="size-4" aria-hidden />
            {t("tokens.new")}
          </button>
        </header>

        {tokens.isLoading ? (
          <LoadingRows rows={3} />
        ) : tokens.isError ? (
          <ErrorState message={errorText(tokens.error)} onRetry={() => tokens.refetch()} />
        ) : (tokens.data ?? []).length === 0 ? (
          <EmptyState message={t("tokens.empty")} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-outline-variant text-xs uppercase tracking-wide text-on-surface-variant">
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.name")}</th>
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.prefix")}</th>
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.created")}</th>
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.lastUsed")}</th>
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.expires")}</th>
                  <th scope="col" className="py-2 pr-3 font-bold">{t("tokens.cols.status")}</th>
                  <th scope="col" className="py-2"><span className="sr-only">{t("tokens.cols.actions")}</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant">
                {tokens.data!.map((tok) => (
                  <tr key={tok.id}>
                    <td className="py-2 pr-3 font-semibold text-on-surface">{tok.name}</td>
                    <td className="py-2 pr-3 font-mono text-xs text-on-surface-variant">{tok.prefix}…</td>
                    <td className="py-2 pr-3 text-on-surface-variant">{formatDate(tok.created_at, never)}</td>
                    <td className="py-2 pr-3 text-on-surface-variant">{formatDate(tok.last_used_at, t("tokens.unused"))}</td>
                    <td className="py-2 pr-3 text-on-surface-variant">{formatDate(tok.expires_at, never)}</td>
                    <td className="py-2 pr-3">
                      <span className={cn("rounded-full px-2.5 py-1 text-xs font-bold", statusTone(tok.status))}>
                        {t(`tokens.status.${tok.status}`)}
                      </span>
                    </td>
                    <td className="py-2 text-right">
                      {tok.status === "active" && (
                        <button
                          type="button"
                          onClick={() => setToRevoke(tok)}
                          className="min-h-11 rounded-full px-3 text-xs font-semibold text-danger hover:bg-danger/10"
                        >
                          {t("tokens.revoke")}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {revoke.isError && <p role="alert" className="mt-3 text-sm text-danger">{errorText(revoke.error)}</p>}
      </section>

      <section aria-labelledby="cli-title" className="rounded-xl border border-outline-variant/10 bg-surface-1 p-6 md:p-8">
        <header className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 id="cli-title" className="flex items-center gap-2 text-xl font-bold text-on-surface">
              <Terminal className="text-primary" aria-hidden />
              {t("tokens.cli.title")}
            </h3>
            <p className="mt-1 max-w-prose text-sm text-on-surface-variant">{t("tokens.cli.intro")}</p>
          </div>
          <a
            href={CLI_DOWNLOAD_PATH}
            download="netloomctl.py"
            className="flex min-h-11 items-center gap-2 rounded-full border border-outline px-5 text-sm font-semibold text-on-surface hover:bg-surface-2"
          >
            <Download className="size-4" aria-hidden />
            {t("tokens.cli.download")}
          </a>
        </header>
        <CopyBlock label={t("tokens.cli.snippetLabel")} value={cliSnippet(window.location.origin)} multiline />
        <p className="mt-3 text-xs text-on-surface-variant">{t("tokens.cli.tlsHint")}</p>
      </section>

      <CreateTokenDialog open={createOpen} onClose={() => setCreateOpen(false)} />

      <ConfirmDialog
        open={toRevoke !== null}
        danger
        busy={revoke.isPending}
        title={t("tokens.revokeTitle", { name: toRevoke?.name ?? "" })}
        body={t("tokens.revokeBody")}
        action={t("tokens.revoke")}
        onCancel={() => setToRevoke(null)}
        onConfirm={() => toRevoke && revoke.mutate(toRevoke.id)}
      />
    </div>
  );
}
