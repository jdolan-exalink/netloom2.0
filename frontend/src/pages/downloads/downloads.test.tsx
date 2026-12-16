import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { formatBytes, platformFromUserAgent } from "@/api/downloads";
import { ToastProvider } from "@/components/ui/toast";
import { setLanguage } from "@/i18n";
import { DownloadsAdminPage } from "./DownloadsAdminPage";
import { DownloadsPublicPage } from "./DownloadsPublicPage";

const publicDownloadsApi = vi.hoisted(() => ({ list: vi.fn() }));
const downloadsApi = vi.hoisted(() => ({
  list: vi.fn(), fetch: vi.fn(), fetchStatus: vi.fn(), upload: vi.fn(), remove: vi.fn(),
}));
vi.mock("@/api/downloads", async (orig) => ({
  ...(await orig<typeof import("@/api/downloads")>()),
  publicDownloadsApi,
  downloadsApi,
}));
const authApi = vi.hoisted(() => ({ me: vi.fn() }));
vi.mock("@/api/auth", async (orig) => ({ ...(await orig<typeof import("@/api/auth")>()), authApi }));

const SHA = "ab".repeat(32);
const ANDROID = {
  platform: "android", available: true, version: "2.1.3", filename: "NETLoom-2.1.3-android.apk", original_name: "NetLoom.apk",
  size: 52_428_800, sha256: SHA, source: "github", fetched_at: "2026-12-10T12:00:00+00:00", url: "/api/downloads/android",
};
const LINUX = { ...ANDROID, platform: "linux", filename: "NETLoom-2.1.3-linux.deb", url: "/api/downloads/linux", sha256: "cd".repeat(32) };
const LISTING = {
  page_url: "https://vpn.acme.test/descargas",
  items: [ANDROID, { platform: "windows", available: false }, LINUX],
};
const IDLE = { running: false, started_at: null, finished_at: null, include_prereleases: null, result: null, error: null };
const ADMIN = { ...LISTING, fetch: IDLE, repo: "jdolan-exalink/netloom2.0-client", has_token: false,
  max_bytes: 400 * 1024 * 1024, min_free_bytes: 500 * 1024 * 1024, free_bytes: 2 * 1024 ** 3 };

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <MemoryRouter>{ui}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

const ANDROID_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36";
const WINDOWS_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36";

beforeEach(() => {
  vi.clearAllMocks();
  act(() => setLanguage("es"));
  publicDownloadsApi.list.mockResolvedValue({ data: LISTING });
  downloadsApi.list.mockResolvedValue({ data: ADMIN });
  downloadsApi.fetchStatus.mockResolvedValue({ data: IDLE });
});
afterEach(() => {
  window.history.pushState({}, "", "/");
});

describe("helpers", () => {
  it("knows the visitor's platform (Android says Linux too)", () => {
    expect(platformFromUserAgent(ANDROID_UA)).toBe("android");
    expect(platformFromUserAgent(WINDOWS_UA)).toBe("windows");
    expect(platformFromUserAgent("Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:120.0) Firefox/120.0")).toBe("linux");
    expect(platformFromUserAgent("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)")).toBeNull();
  });

  it("formats sizes", () => {
    expect(formatBytes(52_428_800, "en")).toBe("50 MB");
    expect(formatBytes(1536, "en")).toBe("1.5 KB");
    expect(formatBytes(null)).toBe("—");
  });
});

describe("Public page /descargas", () => {
  it("renders inside the app without a session and never sends to the login", async () => {
    authApi.me.mockRejectedValue({ response: { status: 401 } });
    window.history.pushState({}, "", "/descargas");
    const { default: App } = await import("@/App");
    render(<App />);
    expect(await screen.findByRole("heading", { level: 1, name: "Descargá NetLoom" })).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Android" })).toBeInTheDocument();
    expect(window.location.pathname).toBe("/descargas");
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument(); // no app shell
  });

  it("shows one card per available file with version, size, date, sha256 and a download link", async () => {
    wrap(<DownloadsPublicPage userAgent={WINDOWS_UA} />);
    const android = await screen.findByRole("region", { name: "Android" });
    expect(within(android).getByText("Versión 2.1.3")).toBeInTheDocument();
    expect(within(android).getByText("50 MB")).toBeInTheDocument();
    expect(within(android).getByText(`SHA-256: ${SHA}`)).toBeInTheDocument();
    expect(within(android).getByText(/orígenes desconocidos/)).toBeInTheDocument();
    const link = within(android).getByRole("link", { name: /Descargar/ });
    expect(link).toHaveAttribute("href", "/api/downloads/android");
    expect(link).toHaveAttribute("download", "NETLoom-2.1.3-android.apk");
    expect(screen.queryByRole("region", { name: "Windows" })).not.toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Linux (.deb)" })).queryByText(/orígenes desconocidos/)).toBeNull();
  });

  it("puts the visitor's platform first and highlights it", async () => {
    wrap(<DownloadsPublicPage userAgent={ANDROID_UA} />);
    await screen.findByRole("region", { name: "Android" });
    const cards = within(screen.getByRole("main")).getAllByRole("region");
    expect(cards[0]).toHaveAccessibleName("Android");
    expect(cards[0]).toHaveAttribute("data-highlighted", "true");
    expect(within(cards[0]).getByText("Tu equipo")).toBeInTheDocument();
    expect(cards[1]).not.toHaveAttribute("data-highlighted");
  });

  it("says when there is nothing yet, and speaks English", async () => {
    publicDownloadsApi.list.mockResolvedValue({ data: { page_url: "x", items: [{ platform: "android", available: false }] } });
    act(() => setLanguage("en"));
    wrap(<DownloadsPublicPage userAgent={WINDOWS_UA} />);
    expect(await screen.findByText(/no apps to download yet/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Get NetLoom" })).toBeInTheDocument();
  });
});

describe("Gestión → Descargas", () => {
  it("lists the platforms with the public link and its QR", async () => {
    wrap(<DownloadsAdminPage />);
    expect(await screen.findByRole("link", { name: "https://vpn.acme.test/descargas" })).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Código QR del link de descargas" })).toBeInTheDocument();
    const windows = screen.getByRole("region", { name: "Windows" });
    expect(within(windows).getByText("Sin archivo")).toBeInTheDocument();
    expect(within(windows).queryByRole("button", { name: "Borrar" })).toBeNull();
    expect(within(screen.getByRole("region", { name: "Android" })).getByText(/Versión 2.1.3/)).toBeInTheDocument();
  });

  it("fetches from GitHub with pre-releases on by default, then polls until done", async () => {
    downloadsApi.fetch.mockResolvedValue({ data: { ...IDLE, running: true } });
    downloadsApi.fetchStatus.mockResolvedValue({ data: { ...IDLE, finished_at: "2026-12-16T10:00:00Z", result: {
      repo: "r", release: "v2.2.0-rc.1", version: "2.2.0-rc.1", prerelease: true,
      platforms: [{ platform: "android", status: "updated" }, { platform: "windows", status: "failed", error: "digest_mismatch" },
        { platform: "linux", status: "missing" }],
    } } });
    wrap(<DownloadsAdminPage />);
    const box = await screen.findByRole("checkbox", { name: "Incluir versiones de prueba (pre-release)" });
    expect(box).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Traer la última versión de GitHub" }));
    expect(downloadsApi.fetch).toHaveBeenCalledWith(true);
    expect(await screen.findByText(/Release v2.2.0-rc.1/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByText(/no coincide con el SHA-256/)).toBeInTheDocument();
    await waitFor(() => expect(downloadsApi.list.mock.calls.length).toBeGreaterThan(1));
  });

  it("explains a GitHub rate limit and suggests a token", async () => {
    downloadsApi.fetchStatus.mockResolvedValue({ data: { ...IDLE, error: "github_rate_limited" } });
    downloadsApi.list.mockResolvedValue({ data: { ...ADMIN, fetch: { ...IDLE, error: "github_rate_limited" } } });
    wrap(<DownloadsAdminPage />);
    expect(await screen.findByText(/GitHub limitó las consultas/)).toBeInTheDocument();
    expect(screen.getByText(/Sin token de GitHub/)).toBeInTheDocument();
  });

  it("can leave pre-releases out and explains a release without installers", async () => {
    downloadsApi.fetch.mockResolvedValue({ data: { ...IDLE, error: "no_assets" } });
    downloadsApi.fetchStatus.mockResolvedValue({ data: { ...IDLE, error: "no_assets" } });
    wrap(<DownloadsAdminPage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /pre-release/ }));
    await userEvent.click(screen.getByRole("button", { name: "Traer la última versión de GitHub" }));
    expect(downloadsApi.fetch).toHaveBeenCalledWith(false);
    expect(await screen.findByText(/no tiene instaladores/)).toBeInTheDocument();
  });

  it("uploads a file for a platform with an optional version and reports low disk", async () => {
    downloadsApi.upload.mockRejectedValueOnce({ response: { status: 507, data: { detail: "insufficient_storage" } } });
    downloadsApi.upload.mockResolvedValueOnce({ data: LINUX });
    wrap(<DownloadsAdminPage />);
    const windows = await screen.findByRole("region", { name: "Windows" });
    const file = new File(["MZ"], "NetLoom-setup.exe", { type: "application/octet-stream" });
    await userEvent.upload(within(windows).getByLabelText(/Subir archivo/), file);
    await userEvent.type(within(windows).getByLabelText("Versión (opcional)"), "2.1.4");
    await userEvent.click(within(windows).getByRole("button", { name: "Subir archivo" }));
    expect(downloadsApi.upload).toHaveBeenCalledWith("windows", file, "2.1.4");
    expect(await screen.findByText(/No hay espacio suficiente/)).toBeInTheDocument();
    await userEvent.click(within(windows).getByRole("button", { name: "Subir archivo" }));
    expect(await screen.findByText("Archivo subido")).toBeInTheDocument();
  });

  it("deletes after confirming", async () => {
    downloadsApi.remove.mockResolvedValue({});
    wrap(<DownloadsAdminPage />);
    const android = await screen.findByRole("region", { name: "Android" });
    await userEvent.click(within(android).getByRole("button", { name: "Borrar" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("¿Borrar el archivo de Android?")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Borrar" }));
    expect(downloadsApi.remove).toHaveBeenCalledWith("android");
    expect(await screen.findByText("Archivo borrado")).toBeInTheDocument();
  });
});
