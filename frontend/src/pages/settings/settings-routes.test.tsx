import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/components/shell/AppShell";
import { ToastProvider } from "@/components/ui/toast";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { setLanguage } from "@/i18n";
import { AdPage } from "./AdPage";
import { BackupPage } from "./BackupPage";
import { DiagnosticsPage } from "./DiagnosticsPage";
import { ServerPage } from "./ServerPage";
import { StatusPage } from "./StatusPage";
import { TokensPage } from "./TokensPage";

const systemApi = vi.hoisted(() => ({
  health: vi.fn(),
  getMetrics: vi.fn(),
  getServerConfig: vi.fn(),
  updateServerConfig: vi.fn(),
  regenerateKey: vi.fn(),
  wgRestart: vi.fn(),
  exportBackup: vi.fn(),
  importBackup: vi.fn(),
  resetOnboarding: vi.fn(),
  getADConfig: vi.fn(),
  updateADConfig: vi.fn(),
  testADConnection: vi.fn(),
  getADGroupsFromServer: vi.fn(),
  getADGroupMappings: vi.fn(),
  createADGroupMapping: vi.fn(),
  deleteADGroupMapping: vi.fn(),
}));
const groupsApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn() }));
const speedTestApi = vi.hoisted(() => ({ ping: vi.fn(), download: vi.fn(), upload: vi.fn() }));

const tokensApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn() }));

vi.mock("@/api/system", () => ({ systemApi }));
vi.mock("@/api/tokens", async (orig) => ({ ...(await orig<typeof import("@/api/tokens")>()), tokensApi }));
vi.mock("@/api/networks", () => ({ groupsApi }));
vi.mock("@/api/speedtest", () => ({ speedTestApi }));
vi.mock("@/api/alerts", async (orig) => ({
  ...(await orig<typeof import("@/api/alerts")>()),
  alertsApi: { list: vi.fn().mockResolvedValue({ data: [] }), ack: vi.fn(), checklist: vi.fn() },
}));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { username: "admin", is_admin: true }, logout: vi.fn() }),
}));

const SERVER_CONFIG = {
  public_key: "srv-public-key=",
  endpoint: "vpn.example.com",
  listen_port: 51820,
  dns: "1.1.1.1",
  mtu: 1420,
  address: "10.169.0.1/24",
  vpn_domain: "",
  admin_port: 7777,
  api_http_port: 7771,
  api_https_port: 7772,
  api_http_enabled: false,
  mesh_enabled: false,
};

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <ToastProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route element={<AppShell />}>
                <Route path="/system" element={<StatusPage />} />
                <Route path="/system/server" element={<ServerPage />} />
                <Route path="/system/backup" element={<BackupPage />} />
                <Route path="/system/ad" element={<AdPage />} />
                <Route path="/system/diagnostics" element={<DiagnosticsPage />} />
                <Route path="/system/tokens" element={<TokensPage />} />
              </Route>
            </Routes>
          </MemoryRouter>
        </ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: false,
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }));
  localStorage.clear();
  act(() => setLanguage("es"));
  Object.values(systemApi).forEach((f) => f.mockReset());
  systemApi.health.mockResolvedValue({ data: { db: "ok", wg_interface: "up", tunnel_count: 3, uptime_seconds: 7200 } });
  systemApi.getMetrics.mockResolvedValue({
    data: { cpu_percent: 12, cpu_count: 4, ram_percent: 40, ram_total_gb: 8, disk_percent: 55, disk_total_gb: 100 },
  });
  systemApi.getServerConfig.mockResolvedValue({ data: SERVER_CONFIG });
  systemApi.getADConfig.mockResolvedValue({ data: { ad_enabled: false, ad_use_ssl: true, ad_require_membership: false } });
  systemApi.getADGroupMappings.mockResolvedValue({ data: [] });
  groupsApi.list.mockResolvedValue({ data: [] });
  tokensApi.list.mockResolvedValue({ data: [] });
});
afterEach(() => vi.unstubAllGlobals());

describe("settings sub-pages", () => {
  it("lists the six sub-pages in the settings context panel", () => {
    renderAt("/system");
    const ctx = screen.getByRole("navigation", { name: "Secciones de Ajustes" });
    const links = within(ctx).getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      "Estado", "Servidor y red", "Copias y mantenimiento", "Active Directory", "Diagnóstico", "Tokens de API",
    ]);
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "/system", "/system/server", "/system/backup", "/system/ad", "/system/diagnostics", "/system/tokens",
    ]);
    expect(within(ctx).getByRole("link", { name: "Estado" })).toHaveAttribute("aria-current", "page");
  });

  it("/system shows the system status", async () => {
    renderAt("/system");
    expect(screen.getByRole("heading", { level: 1, name: "Estado" })).toBeInTheDocument();
    expect(screen.getByText("Estado del servidor")).toBeInTheDocument();
    expect(await screen.findByText("12%")).toBeInTheDocument();
    expect(screen.queryByText("Configuración general")).toBeNull();
    expect(screen.queryByRole("group", { name: "Secciones de ajustes" })).toBeNull();
  });

  it("/system/server shows the server form", async () => {
    renderAt("/system/server");
    expect(screen.getByRole("heading", { level: 1, name: "Servidor y red" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: /Configuración general/ })).toBeInTheDocument();
    expect(screen.getByText("srv-public-key=")).toBeInTheDocument();
    expect(screen.queryByText("Respaldo y restauración")).toBeNull();
    const ctx = screen.getByRole("navigation", { name: "Secciones de Ajustes" });
    expect(within(ctx).getByRole("link", { name: "Servidor y red" })).toHaveAttribute("aria-current", "page");
  });

  it("/system/backup shows backups and the onboarding reset", () => {
    renderAt("/system/backup");
    expect(screen.getByRole("heading", { level: 1, name: "Copias y mantenimiento" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Respaldo y restauración/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Reiniciar asistente de configuración/ })).toBeInTheDocument();
    expect(screen.queryByText("Configuración general")).toBeNull();
  });

  it("/system/ad shows the Active Directory settings", async () => {
    renderAt("/system/ad");
    expect(screen.getByRole("heading", { level: 1, name: "Active Directory" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: /Integración con Active Directory/ })).toBeInTheDocument();
  });

  it("/system/diagnostics shows the speed test", () => {
    renderAt("/system/diagnostics");
    expect(screen.getByRole("heading", { level: 1, name: "Diagnóstico" })).toBeInTheDocument();
    expect(screen.getByText("Endpoints de la API")).toBeInTheDocument();
    expect(screen.queryByText("Estado del servidor")).toBeNull();
  });

  it("/system/tokens shows the API tokens and the CLI snippet", async () => {
    renderAt("/system/tokens");
    expect(screen.getByRole("heading", { level: 1, name: "Tokens de API" })).toBeInTheDocument();
    expect(await screen.findByText("Todavía no creaste ningún token.")).toBeInTheDocument();
    expect(screen.getByLabelText("Cómo usarlo")).toHaveTextContent("python3 netloomctl.py peers list");
  });
});
