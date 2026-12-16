import client from "./client";

export type DownloadPlatform = "android" | "windows" | "linux";
export const DOWNLOAD_PLATFORMS: readonly DownloadPlatform[] = ["android", "windows", "linux"];

export interface DownloadItem {
  platform: DownloadPlatform;
  available: boolean;
  version?: string | null;
  /** What the browser saves it as (NETLoom-<version>-<platform>.<ext>). */
  filename?: string;
  original_name?: string | null;
  size?: number;
  sha256?: string;
  source?: "github" | "upload";
  fetched_at?: string;
  /** Same-origin path of the file. */
  url?: string;
}

export interface DownloadsListing {
  /** The public page (/descargas) on the panel's public URL. */
  page_url: string;
  items: DownloadItem[];
}

export interface FetchPlatformResult {
  platform: DownloadPlatform;
  status: "updated" | "unchanged" | "failed" | "missing";
  error?: string | null;
  version?: string | null;
  asset?: string;
}

export interface FetchStatus {
  running: boolean;
  started_at: string | null;
  finished_at: string | null;
  include_prereleases: boolean | null;
  result: { repo: string; release: string | null; version: string | null; prerelease: boolean; platforms: FetchPlatformResult[] } | null;
  /** Code of a failure of the whole fetch (github_rate_limited, no_release, no_assets, …). */
  error: string | null;
}

export interface AdminDownloads extends DownloadsListing {
  fetch: FetchStatus;
  repo: string;
  has_token: boolean;
  max_bytes: number;
  min_free_bytes: number;
  free_bytes: number | null;
}

/** Public: no session needed (the page /descargas). */
export const publicDownloadsApi = {
  list: () => client.get<DownloadsListing>("/downloads"),
};

/** Superadmins (global: the files are the server's). */
export const downloadsApi = {
  list: () => client.get<AdminDownloads>("/system/downloads"),
  fetch: (includePrereleases: boolean) =>
    client.post<FetchStatus>("/system/downloads/fetch", { include_prereleases: includePrereleases }),
  fetchStatus: () => client.get<FetchStatus>("/system/downloads/fetch"),
  upload: (platform: DownloadPlatform, file: File, version?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (version?.trim()) form.append("version", version.trim());
    return client.post<DownloadItem>(`/system/downloads/${platform}`, form, {
      headers: { "Content-Type": "multipart/form-data" },
    });
  },
  remove: (platform: DownloadPlatform) => client.delete(`/system/downloads/${platform}`),
};

/** The visitor's platform from the user agent (Android before Linux: Android's UA says Linux too). */
export function platformFromUserAgent(ua: string): DownloadPlatform | null {
  const s = ua.toLowerCase();
  if (s.includes("android")) return "android";
  if (s.includes("windows")) return "windows";
  if (s.includes("iphone") || s.includes("ipad") || s.includes("mac os") || s.includes("cros")) return null;
  if (s.includes("linux") || s.includes("x11")) return "linux";
  return null;
}

/** 1536 → "1.5 KB"; base 1024, like file managers. */
export function formatBytes(n: number | null | undefined, locale?: string): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  const digits = i === 0 || v >= 100 ? 0 : 1;
  return `${v.toLocaleString(locale, { maximumFractionDigits: digits, minimumFractionDigits: 0 })} ${units[i]}`;
}
