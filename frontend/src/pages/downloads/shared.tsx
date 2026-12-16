import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { Monitor, Smartphone, Terminal, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { publicDownloadsApi, type DownloadPlatform } from "@/api/downloads";
import { errorDetail } from "@/lib/roles";

export const PLATFORM_ICON: Record<DownloadPlatform, LucideIcon> = {
  android: Smartphone,
  windows: Monitor,
  linux: Terminal,
};

const KNOWN = [
  "github_rate_limited", "github_unreachable", "github_auth", "github_repo_not_found", "github_error", "bad_repo",
  "no_release", "no_assets", "insufficient_storage", "too_large", "digest_mismatch", "download_failed", "timeout",
  "fetch_running", "bad_extension", "bad_file", "bad_version", "not_found", "unexpected",
];

/** Server error code (or an axios error carrying one) → a sentence. Unknown text is never shown raw as a key. */
export function downloadErrorText(t: TFunction, err: unknown): string {
  const code = typeof err === "string" ? err : errorDetail(err);
  if (code && KNOWN.includes(code)) return t(`downloads.errors.${code}`);
  if (typeof err !== "string" && (err as { response?: { status?: number } })?.response?.status === 507) {
    return t("downloads.errors.insufficient_storage");
  }
  return t("downloads.errors.generic", { message: code ?? (err as Error)?.message ?? "" });
}

export function formatDate(iso: string | null | undefined, lang: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString(lang, { year: "numeric", month: "short", day: "numeric" });
}

export function usePublicDownloads() {
  return useQuery({
    queryKey: ["public-downloads"],
    queryFn: () => publicDownloadsApi.list().then((r) => r.data),
    retry: false,
    staleTime: 60_000,
  });
}

/** "Bajá la app desde <link>": only when the server has at least one app to offer. */
export function AppDownloadsLink({ className }: { className?: string }) {
  const { t } = useTranslation();
  const q = usePublicDownloads();
  if (!q.data || !q.data.items.some((i) => i.available)) return null;
  return (
    <p className={className ?? "text-sm text-on-surface-variant"}>
      {t("downloads.getApp")}{" "}
      <a href={q.data.page_url} className="break-all font-semibold text-primary underline-offset-2 hover:underline">
        {q.data.page_url}
      </a>
    </p>
  );
}
