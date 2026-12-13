import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Alert } from "@/api/alerts";
import { setLanguage } from "@/i18n";
import { NotificationBell, relativeTime } from "./NotificationBell";

const api = vi.hoisted(() => ({ list: vi.fn(), ack: vi.fn(), checklist: vi.fn() }));
vi.mock("@/api/alerts", async (orig) => ({ ...(await orig<typeof import("@/api/alerts")>()), alertsApi: api }));

function alert(over: Partial<Alert> = {}): Alert {
  return {
    id: 1, kind: "site_offline", severity: "warning", subject: "Sucursal Rosario", subject_id: 30,
    message: "El sitio «Sucursal Rosario» no tiene conexión hace 12 min",
    created_at: new Date(Date.now() - 12 * 60_000).toISOString().replace("Z", ""),
    resolved_at: null, acknowledged_at: null, acknowledged_by: null, ...over,
  };
}

function renderBell() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <NotificationBell />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.list.mockReset();
  api.ack.mockReset();
  act(() => setLanguage("es"));
});

describe("Campana de notificaciones", () => {
  it("shows the number of unacknowledged alerts", async () => {
    api.list.mockResolvedValue({
      data: [alert(), alert({ id: 2, kind: "wg_down", severity: "critical", subject: "wg0" }),
        alert({ id: 3, kind: "disk_low", acknowledged_at: "2026-12-13T10:00:00" })],
    });
    renderBell();
    expect(await screen.findByTestId("alerts-badge")).toHaveTextContent("2");
    expect(screen.getByRole("button", { name: "Notificaciones: 2 alertas abiertas" })).toBeInTheDocument();
    expect(api.list).toHaveBeenCalledWith("open");
  });

  it("has no badge when there are no alerts and says so", async () => {
    api.list.mockResolvedValue({ data: [] });
    renderBell();
    await userEvent.click(await screen.findByRole("button", { name: "Notificaciones" }));
    expect(screen.queryByTestId("alerts-badge")).toBeNull();
    expect(await screen.findByText("Todo en orden: no hay alertas abiertas.")).toBeInTheDocument();
  });

  it("lists alerts with severity and time, and acknowledges one", async () => {
    api.list.mockResolvedValue({ data: [alert()] });
    api.ack.mockResolvedValue({ data: alert({ acknowledged_at: "2026-12-13T12:00:00", acknowledged_by: 1 }) });
    renderBell();
    await screen.findByTestId("alerts-badge");
    await userEvent.click(screen.getByRole("button", { name: /Notificaciones/ }));
    const panel = screen.getByRole("dialog", { name: "Alertas abiertas" });
    expect(within(panel).getByText("Sitio sin conexión")).toBeInTheDocument();
    expect(within(panel).getByText(/Sucursal Rosario/, { selector: "span" })).toBeInTheDocument();
    expect(within(panel).getByText("Aviso")).toBeInTheDocument();
    expect(within(panel).getByText("hace 12 minutos")).toBeInTheDocument();

    api.list.mockResolvedValue({ data: [alert({ acknowledged_at: "2026-12-13T12:00:00" })] });
    await userEvent.click(within(panel).getByRole("button", { name: "Entendido" }));
    expect(api.ack).toHaveBeenCalledWith(1);
    await waitFor(() => expect(screen.queryByTestId("alerts-badge")).toBeNull());
    expect(within(panel).getByText("Vista")).toBeInTheDocument();
  });

  it("formats server (naive UTC) times relative to now", () => {
    const now = Date.parse("2026-12-13T12:00:00Z");
    expect(relativeTime("2026-12-13T09:00:00", "en", now)).toBe("3 hours ago");
    expect(relativeTime("2026-12-13T11:59:30", "en", now)).toBeNull();
  });
});
