import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Github, Loader2, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  DOWNLOAD_PLATFORMS,
  downloadsApi,
  formatBytes,
  type AdminDownloads,
  type DownloadItem,
  type DownloadPlatform,
  type FetchStatus,
} from "@/api/downloads";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useToast } from "@/components/ui/toast";
import { copyText } from "@/lib/clipboard";
import { QrImage } from "@/pages/devices/QrEnrollDialog";
import { PLATFORM_ICON, downloadErrorText, formatDate } from "./shared";

const ACCEPT: Record<DownloadPlatform, string> = {
  android: ".apk,application/vnd.android.package-archive",
  windows: ".exe,.msi",
  linux: ".deb",
};
const ADMIN_KEY = ["admin-downloads"];
const FETCH_KEY = ["admin-downloads-fetch"];

function PublicLink({ url }: { url: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <section aria-labelledby="dl-link" className="flex flex-col gap-4 rounded-m3-xl bg-surface-1 p-6 sm:flex-row sm:items-center">
      <div className="min-w-0 flex-1 space-y-2">
        <h2 id="dl-link" className="text-lg font-bold text-on-surface">{t("downloads.admin.publicLink")}</h2>
        <p className="text-sm text-on-surface-variant">{t("downloads.admin.publicLinkHint")}</p>
        <div className="flex flex-wrap items-center gap-2">
          <a href={url} target="_blank" rel="noreferrer" className="break-all font-mono text-sm text-primary underline-offset-2 hover:underline">
            {url}
          </a>
          <button
            type="button"
            onClick={() => {
              void copyText(url).then((ok) => {
                if (!ok) return;
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
              });
            }}
            className="flex min-h-9 items-center gap-1.5 rounded-full border border-outline px-3 text-xs font-semibold text-on-surface hover:bg-surface-2"
          >
            {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
            {copied ? t("downloads.admin.copied") : t("downloads.admin.copy")}
          </button>
        </div>
      </div>
      <QrImage value={url} label={t("downloads.admin.qrLabel")} />
    </section>
  );
}

function FetchPanel({ data }: { data: AdminDownloads }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const toast = useToast();
  const [pre, setPre] = useState(true);
  const status = useQuery({
    queryKey: FETCH_KEY,
    queryFn: () => downloadsApi.fetchStatus().then((r) => r.data),
    initialData: data.fetch,
    refetchInterval: (q) => (q.state.data?.running ? 1500 : false),
  });
  const running = status.data?.running ?? false;
  const wasRunning = useRef(running);
  useEffect(() => {
    if (wasRunning.current && !running) {
      void qc.invalidateQueries({ queryKey: ADMIN_KEY });
      void qc.invalidateQueries({ queryKey: ["public-downloads"] });
    }
    wasRunning.current = running;
  }, [running, qc]);

  const start = useMutation({
    mutationFn: () => downloadsApi.fetch(pre).then((r) => r.data),
    onSuccess: (s: FetchStatus) => qc.setQueryData(FETCH_KEY, s),
    onError: (err) => toast({ tone: "error", title: downloadErrorText(t, err) }),
  });

  const last = status.data;
  return (
    <section aria-labelledby="dl-github" className="space-y-3 rounded-m3-xl bg-surface-1 p-6">
      <h2 id="dl-github" className="flex items-center gap-2 text-lg font-bold text-on-surface">
        <Github className="size-5 text-primary" aria-hidden />
        {t("downloads.admin.github.title")}
      </h2>
      <p className="text-sm text-on-surface-variant">{t("downloads.admin.github.desc", { repo: data.repo })}</p>
      {!data.has_token && <p className="text-xs text-on-surface-variant">{t("downloads.admin.github.noToken")}</p>}
      <label className="flex min-h-11 items-center gap-2 text-sm text-on-surface">
        <input type="checkbox" className="size-4 accent-primary" checked={pre} onChange={(e) => setPre(e.target.checked)} />
        {t("downloads.admin.github.prereleases")}
      </label>
      <button
        type="button"
        disabled={running || start.isPending}
        onClick={() => start.mutate()}
        className="flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-bold text-on-primary disabled:opacity-60"
      >
        {running || start.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Github className="size-4" aria-hidden />}
        {running ? t("downloads.admin.github.fetching") : t("downloads.admin.github.fetch")}
      </button>
      {!running && last?.error && (
        <p role="alert" className="text-sm text-danger">{downloadErrorText(t, last.error)}</p>
      )}
      {!running && last?.result && (
        <div className="rounded-m3-md bg-surface-2 p-3 text-sm" role="status">
          <p className="font-semibold text-on-surface">
            {t("downloads.admin.github.doneTitle")} · {t("downloads.admin.github.done", { release: last.result.release ?? "—" })}
          </p>
          <ul className="mt-1 space-y-0.5">
            {last.result.platforms.map((p) => (
              <li key={p.platform} className={p.status === "failed" ? "text-danger" : "text-on-surface-variant"}>
                {t(`downloads.platforms.${p.platform}`)}: {t(`downloads.admin.github.status.${p.status}`)}
                {p.error ? ` — ${downloadErrorText(t, p.error)}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function PlatformRow({ item }: { item: DownloadItem }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [version, setVersion] = useState("");
  const [confirm, setConfirm] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const Icon = PLATFORM_ICON[item.platform];
  const name = t(`downloads.platforms.${item.platform}`);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ADMIN_KEY });
    void qc.invalidateQueries({ queryKey: ["public-downloads"] });
  };

  const upload = useMutation({
    mutationFn: () => downloadsApi.upload(item.platform, file as File, version),
    onSuccess: () => {
      setFile(null);
      setVersion("");
      if (inputRef.current) inputRef.current.value = "";
      toast({ tone: "success", title: t("downloads.admin.uploaded") });
      refresh();
    },
    onError: (err) => toast({ tone: "error", title: downloadErrorText(t, err) }),
  });
  const remove = useMutation({
    mutationFn: () => downloadsApi.remove(item.platform),
    onSuccess: () => {
      setConfirm(false);
      toast({ tone: "success", title: t("downloads.admin.deleted") });
      refresh();
    },
    onError: (err) => {
      setConfirm(false);
      toast({ tone: "error", title: downloadErrorText(t, err) });
    },
  });

  return (
    <section aria-labelledby={`adm-dl-${item.platform}`} className="space-y-3 rounded-m3-xl bg-surface-1 p-5">
      <div className="flex items-start gap-3">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-surface-2">
          <Icon className="size-5 text-primary" aria-hidden />
        </div>
        <div className="min-w-0 flex-1">
          <h3 id={`adm-dl-${item.platform}`} className="font-bold text-on-surface">{name}</h3>
          {item.available ? (
            <div className="text-sm text-on-surface-variant">
              <p>
                {item.version ? t("downloads.public.version", { version: item.version }) : t("downloads.public.noVersion")}
                {" · "}{formatBytes(item.size, i18n.language)}{" · "}{formatDate(item.fetched_at, i18n.language)}
                {item.source ? ` · ${t(`downloads.admin.source.${item.source}`)}` : ""}
              </p>
              {item.original_name && <p className="truncate text-xs">{t("downloads.admin.originalName")}: {item.original_name}</p>}
              <p className="break-all font-mono text-[11px]">{t("downloads.public.sha256")}: {item.sha256}</p>
            </div>
          ) : (
            <p className="text-sm text-on-surface-variant">{t("downloads.admin.notAvailable")}</p>
          )}
        </div>
        {item.available && (
          <button
            type="button"
            onClick={() => setConfirm(true)}
            className="flex min-h-9 items-center gap-1.5 rounded-full border border-danger/50 px-3 text-xs font-semibold text-danger hover:bg-danger/10"
          >
            <Trash2 className="size-3.5" aria-hidden />
            {t("downloads.admin.delete")}
          </button>
        )}
      </div>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (file) upload.mutate();
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("downloads.admin.upload")} ({t(`downloads.admin.accept.${item.platform}`)})
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPT[item.platform]}
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="text-sm text-on-surface file:mr-2 file:rounded-full file:border-0 file:bg-surface-2 file:px-3 file:py-1.5 file:text-xs file:font-semibold"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-on-surface-variant">
          {t("downloads.admin.uploadVersion")}
          <input
            value={version}
            onChange={(e) => setVersion(e.target.value)}
            maxLength={64}
            className="min-h-9 w-36 rounded-m3-md border border-outline bg-surface px-2 text-sm text-on-surface"
          />
        </label>
        <button
          type="submit"
          disabled={!file || upload.isPending}
          className="flex min-h-9 items-center gap-1.5 rounded-full bg-primary px-4 text-xs font-bold text-on-primary disabled:opacity-50"
        >
          {upload.isPending ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Upload className="size-3.5" aria-hidden />}
          {upload.isPending ? t("downloads.admin.uploading") : t("downloads.admin.upload")}
        </button>
      </form>
      <ConfirmDialog
        open={confirm}
        title={t("downloads.admin.deleteTitle", { platform: name })}
        body={t("downloads.admin.deleteBody")}
        action={t("downloads.admin.delete")}
        danger
        busy={remove.isPending}
        onConfirm={() => remove.mutate()}
        onCancel={() => setConfirm(false)}
      />
    </section>
  );
}

/** Gestión → Descargas (superadmins): the installers the public page /descargas offers. */
export function DownloadsAdminPage() {
  const { t, i18n } = useTranslation();
  const q = useQuery({ queryKey: ADMIN_KEY, queryFn: () => downloadsApi.list().then((r) => r.data) });
  const byPlatform = new Map((q.data?.items ?? []).map((i) => [i.platform, i]));

  return (
    <div className="space-y-6 pb-16">
      <header>
        <h1 className="text-[26px] font-extrabold tracking-tight text-on-surface">{t("downloads.admin.title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-on-surface-variant">{t("downloads.admin.intro")}</p>
      </header>
      {q.isLoading ? (
        <p className="text-sm text-on-surface-variant">{t("common.loading")}</p>
      ) : q.isError || !q.data ? (
        <p role="alert" className="text-sm text-danger">{downloadErrorText(t, q.error)}</p>
      ) : (
        <>
          <PublicLink url={q.data.page_url} />
          <FetchPanel data={q.data} />
          <p className="text-xs text-on-surface-variant">
            {t("downloads.admin.disk", {
              free: formatBytes(q.data.free_bytes, i18n.language),
              max: formatBytes(q.data.max_bytes, i18n.language),
              margin: formatBytes(q.data.min_free_bytes, i18n.language),
            })}
          </p>
          <div className="grid gap-4">
            {DOWNLOAD_PLATFORMS.map((p) => (
              <PlatformRow key={p} item={byPlatform.get(p) ?? { platform: p, available: false }} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
