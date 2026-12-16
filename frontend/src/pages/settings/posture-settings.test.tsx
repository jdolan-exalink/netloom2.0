import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { PostureSettings } from "./PostureSettings";

const systemApi = vi.hoisted(() => ({
  getPosture: vi.fn(), updatePosture: vi.fn(),
  getSessionExpiry: vi.fn(), updateSessionExpiry: vi.fn(),
  listDeviceIntegrations: vi.fn(), createDeviceIntegration: vi.fn(), updateDeviceIntegration: vi.fn(),
  deleteDeviceIntegration: vi.fn(), syncDeviceIntegration: vi.fn(), rotateDeviceIntegrationToken: vi.fn(),
}));
vi.mock("@/api/system", () => ({ systemApi }));
const auth = vi.hoisted(() => ({ user: { username: "admin", is_admin: true, is_superadmin: true } as Record<string, unknown> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("@/api/posture-checks", () => ({ postureChecksApi: {
  list: vi.fn().mockResolvedValue({ data: [] }),
  geoip: vi.fn().mockResolvedValue({ data: { loaded: false, path: null, database_type: null, build_date: null, error: null } }),
} }));

const SETTINGS = {
  mode: "warn", disk_encryption: false, antivirus: false, firewall: false, managed: false, min_os: {},
  counts: { ok: 4, failing: 1, unknown: 2 }, would_quarantine: 3,
};

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><PostureSettings /></QueryClientProvider>);
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  systemApi.getPosture.mockResolvedValue({ data: SETTINGS });
  systemApi.getSessionExpiry.mockResolvedValue({ data: { days: null, devices: 0, expired: 0, would_expire: 0 } });
  systemApi.listDeviceIntegrations.mockResolvedValue({ data: [] });
  systemApi.updatePosture.mockImplementation((body: object) => Promise.resolve({ data: { ...SETTINGS, ...body } }));
});

describe("PostureSettings", () => {
  it("shows the mode, the counts and that devices report on themselves", async () => {
    renderIt();
    expect(await screen.findByRole("radio", { name: "Solo avisar" })).toBeChecked();
    expect(screen.getByText(/3 equipos quedarían en cuarentena/)).toBeInTheDocument();
    expect(screen.getByText(/informa sobre sí mismo/)).toBeInTheDocument();
  });

  it("saves the requirements and the minimum OS versions", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("radio", { name: "Exigir" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Disco cifrado" }));
    await userEvent.type(screen.getByLabelText("Versión mínima de Windows"), "10.0.19045");
    await userEvent.click(screen.getByRole("button", { name: "Guardar requisitos" }));
    expect(systemApi.updatePosture).toHaveBeenCalledWith({
      mode: "enforce", disk_encryption: true, antivirus: false, firewall: false, managed: false,
      min_os: { windows: "10.0.19045", macos: "", linux: "", android: "", ios: "" },
    });
  });

  it("requires a managed device", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Equipo gestionado: algún MDM/EDR dice que cumple" }));
    await userEvent.click(screen.getByRole("button", { name: "Guardar requisitos" }));
    expect(systemApi.updatePosture).toHaveBeenCalledWith(expect.objectContaining({ managed: true }));
  });
});

describe("Postura page", () => {
  it("has its own title and leaves MDM/EDR to Integraciones", async () => {
    const { PosturePage } = await import("@/pages/posture/PosturePage");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><PosturePage /></QueryClientProvider>);
    expect(screen.getByRole("heading", { level: 1, name: "Postura" })).toBeInTheDocument();
    expect(await screen.findByRole("radio", { name: "Solo avisar" })).toBeChecked();
    expect(screen.queryByRole("heading", { name: "MDM / EDR" })).toBeNull();
    expect(systemApi.listDeviceIntegrations).not.toHaveBeenCalled();
    expect(await screen.findByRole("heading", { name: "Vencimiento de sesión" })).toBeInTheDocument();
  });

  it("lets an organization admin manage per-rule checks but not the global requirements", async () => {
    auth.user = { username: "jefa", is_admin: true, is_superadmin: false, org_id: 2 };
    const { PosturePage } = await import("@/pages/posture/PosturePage");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><PosturePage /></QueryClientProvider>);
    expect(await screen.findByRole("heading", { name: "Checks por regla" })).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Solo avisar" })).toBeNull();
    expect(systemApi.getPosture).not.toHaveBeenCalled();
    auth.user = { username: "admin", is_admin: true, is_superadmin: true };
  });
});
