import { Download, Loader2, Network, TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";
import { formatBytes, platformFromUserAgent, type DownloadItem, type DownloadPlatform } from "@/api/downloads";
import { LanguageToggle } from "@/components/ui/language-toggle";
import { cn } from "@/lib/utils";
import { PLATFORM_ICON, formatDate, usePublicDownloads } from "./shared";

function DownloadCard({ item, highlighted }: { item: DownloadItem; highlighted: boolean }) {
  const { t, i18n } = useTranslation();
  const Icon = PLATFORM_ICON[item.platform];
  const title = t(`downloads.platforms.${item.platform}`);
  return (
    <section
      aria-labelledby={`dl-${item.platform}`}
      data-highlighted={highlighted || undefined}
      className={cn(
        "rounded-xl border bg-surface-1 p-5 shadow-sm",
        highlighted ? "border-primary ring-2 ring-primary/40" : "border-outline-variant/40",
      )}
    >
      <div className="flex items-center gap-3">
        <div className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-surface-2">
          <Icon className="size-6 text-primary" aria-hidden />
        </div>
        <div className="min-w-0 flex-1">
          <h2 id={`dl-${item.platform}`} className="text-lg font-bold text-on-surface">{title}</h2>
          <p className="text-sm text-on-surface-variant">
            {item.version ? t("downloads.public.version", { version: item.version }) : t("downloads.public.noVersion")}
          </p>
        </div>
        {highlighted && (
          <span className="shrink-0 rounded-full bg-primary/15 px-2.5 py-1 text-xs font-bold text-primary">
            {t("downloads.public.yourDevice")}
          </span>
        )}
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
        <div>
          <dt className="text-xs text-on-surface-variant">{t("downloads.public.size")}</dt>
          <dd className="font-semibold text-on-surface">{formatBytes(item.size, i18n.language)}</dd>
        </div>
        <div>
          <dt className="text-xs text-on-surface-variant">{t("downloads.public.date")}</dt>
          <dd className="font-semibold text-on-surface">{formatDate(item.fetched_at, i18n.language)}</dd>
        </div>
      </dl>
      <a
        href={item.url}
        download={item.filename}
        className={cn(
          "mt-4 flex min-h-12 w-full items-center justify-center gap-2 rounded-full px-5 text-base font-bold",
          highlighted ? "bg-primary text-on-primary" : "border border-primary text-primary hover:bg-primary/10",
        )}
      >
        <Download className="size-5" aria-hidden />
        {t("downloads.public.download")}
        <span className="sr-only"> {title}</span>
      </a>
      {item.platform === "android" && (
        <p className="mt-3 flex gap-2 rounded-m3-md bg-surface-2 p-3 text-xs text-on-surface-variant" role="note">
          <TriangleAlert className="size-4 shrink-0 text-warning" aria-hidden />
          {t("downloads.public.androidNote")}
        </p>
      )}
      {item.sha256 && (
        <p className="mt-3 break-all font-mono text-[11px] leading-snug text-on-surface-variant">
          {t("downloads.public.sha256")}: {item.sha256}
        </p>
      )}
    </section>
  );
}

/** /descargas — public, no session: the app installers this server offers (docs/DESCARGAS.md). */
export function DownloadsPublicPage({ userAgent }: { userAgent?: string }) {
  const { t } = useTranslation();
  const q = usePublicDownloads();
  const ua = userAgent ?? (typeof navigator !== "undefined" ? navigator.userAgent : "");
  const mine: DownloadPlatform | null = platformFromUserAgent(ua);
  const items = (q.data?.items ?? []).filter((i) => i.available);
  // The visitor's platform first.
  items.sort((a, b) => Number(b.platform === mine) - Number(a.platform === mine));

  return (
    <div className="min-h-dvh bg-surface px-4 pb-12 pt-6">
      <div className="mx-auto flex max-w-xl justify-end"><LanguageToggle /></div>
      <main className="mx-auto max-w-xl">
        <div className="mb-6 mt-4 flex flex-col items-center gap-3 text-center">
          <div className="flex items-center gap-3">
            <div className="flex size-11 items-center justify-center rounded-xl kinetic-gradient">
              <Network className="size-6 text-on-primary-container" aria-hidden />
            </div>
            <span className="text-2xl font-black tracking-tighter text-on-surface">NETLoom</span>
          </div>
          <h1 className="text-xl font-bold text-on-surface">{t("downloads.public.title")}</h1>
          <p className="text-sm text-on-surface-variant">{t("downloads.public.intro")}</p>
        </div>

        {q.isLoading ? (
          <p className="flex items-center justify-center gap-2 text-sm text-on-surface-variant">
            <Loader2 className="size-4 animate-spin" aria-hidden /> {t("downloads.public.loading")}
          </p>
        ) : q.isError ? (
          <p role="alert" className="rounded-xl bg-surface-1 p-5 text-center text-sm text-danger">{t("downloads.public.loadError")}</p>
        ) : items.length === 0 ? (
          <p className="rounded-xl bg-surface-1 p-5 text-center text-sm text-on-surface-variant">{t("downloads.public.empty")}</p>
        ) : (
          <div className="flex flex-col gap-4">
            {items.map((item) => (
              <DownloadCard key={item.platform} item={item} highlighted={item.platform === mine} />
            ))}
          </div>
        )}
        {mine === null && items.length > 0 && /iphone|ipad|mac os/i.test(ua) && (
          <p className="mt-4 text-center text-xs text-on-surface-variant">{t("downloads.public.iosNote")}</p>
        )}
      </main>
    </div>
  );
}
