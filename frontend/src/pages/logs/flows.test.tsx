import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { FlowLogsSettings } from "@/pages/settings/FlowLogsSettings";
import { FlowsTab, formatBytes } from "./FlowsTab";

const flowLogsApi = vi.hoisted(() => ({
  list: vi.fn(),
  exportCsv: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}));
vi.mock("@/api/flow-logs", () => ({ flowLogsApi }));
const peersApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/peers", () => ({ peersApi }));
const auth = vi.hoisted(() => ({ user: { id: 1, is_superadmin: true } as { id: number; is_superadmin: boolean } }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const ROW = {
  id: 1, org_id: 1, peer_id: 3, peer_name: "notebook-juan", user_id: 2, protocol: "tcp",
  src_ip: "10.8.0.2", src_port: 5555, dst_ip: "10.10.10.5", dst_port: 22,
  started_at: "2026-12-15T10:00:00", ended_at: "2026-12-15T10:05:00",
  bytes_out: 1536, bytes_in: 2_097_152, packets_out: 10, packets_in: 20,
};

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  act(() => setLanguage("es"));
  vi.clearAllMocks();
  auth.user = { id: 1, is_superadmin: true };
  flowLogsApi.list.mockResolvedValue({ data: [ROW] });
  peersApi.list.mockResolvedValue({ data: [{ id: 3, name: "notebook-juan" }] });
  flowLogsApi.getSettings.mockResolvedValue({
    data: { enabled: true, retention_days: 7, running: true, last_error: null },
  });
  flowLogsApi.updateSettings.mockResolvedValue({
    data: { enabled: true, retention_days: 30, running: true, last_error: null },
  });
});

describe("formatBytes", () => {
  it("reads like a person would say it", () => {
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(2_097_152)).toBe("2.0 MB");
  });
});

describe("Flujos", () => {
  it("lists flows with device, destination and bytes", async () => {
    wrap(<FlowsTab />);
    expect(await screen.findByRole("cell", { name: "notebook-juan" })).toBeInTheDocument();
    expect(screen.getByText("10.10.10.5:22")).toBeInTheDocument();
    expect(screen.getByText("1.5 KB")).toBeInTheDocument();
    expect(screen.getByText("2.0 MB")).toBeInTheDocument();
    expect(screen.getByText("5 min")).toBeInTheDocument();
  });

  it("sends the port filter to the API", async () => {
    wrap(<FlowsTab />);
    await screen.findByRole("cell", { name: "notebook-juan" });
    await userEvent.type(screen.getByLabelText("Puerto"), "22");
    await waitFor(() =>
      expect(flowLogsApi.list).toHaveBeenLastCalledWith(expect.objectContaining({ dst_port: 22 })),
    );
  });

  it("tells a superadmin where to turn it on when it is off", async () => {
    flowLogsApi.list.mockResolvedValue({ data: [] });
    flowLogsApi.getSettings.mockResolvedValue({
      data: { enabled: false, retention_days: 7, running: false, last_error: null },
    });
    wrap(<FlowsTab />);
    expect(await screen.findByText(/Sistema → Servidor/)).toBeInTheDocument();
  });

  it("does not ask an organization admin's browser for the settings", async () => {
    auth.user = { id: 5, is_superadmin: false };
    flowLogsApi.list.mockResolvedValue({ data: [] });
    wrap(<FlowsTab />);
    expect(await screen.findByText(/Todavía no hay flujos/)).toBeInTheDocument();
    expect(flowLogsApi.getSettings).not.toHaveBeenCalled();
  });
});

describe("Logs de flujo (Sistema → Servidor)", () => {
  it("saves switch and retention and shows the collector error", async () => {
    flowLogsApi.getSettings.mockResolvedValue({
      data: { enabled: false, retention_days: 7, running: false, last_error: "conntrack terminó (código 1)" },
    });
    wrap(<FlowLogsSettings />);
    expect(await screen.findByText(/conntrack terminó/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("switch", { name: "Logs de flujo" }));
    const days = screen.getByLabelText("Retención (días)");
    await userEvent.clear(days);
    await userEvent.type(days, "30");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    await waitFor(() =>
      expect(flowLogsApi.updateSettings).toHaveBeenCalledWith({ enabled: true, retention_days: 30 }),
    );
  });
});
