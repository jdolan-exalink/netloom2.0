import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SessionExpirySettings } from "./SessionExpirySettings";

const systemApi = vi.hoisted(() => ({ getSessionExpiry: vi.fn(), updateSessionExpiry: vi.fn() }));
vi.mock("@/api/system", () => ({ systemApi }));

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><SessionExpirySettings /></QueryClientProvider>);
}

beforeEach(() => {
  systemApi.getSessionExpiry.mockReset();
  systemApi.updateSessionExpiry.mockReset();
  systemApi.getSessionExpiry.mockImplementation((days?: number) =>
    Promise.resolve({ data: { days: null, devices: 6, expired: 0, would_expire: days === 7 ? 2 : 0 } }));
  systemApi.updateSessionExpiry.mockImplementation((days: number | null) =>
    Promise.resolve({ data: { days, devices: 6, expired: 0, would_expire: 0 } }));
});

describe("SessionExpirySettings", () => {
  it("is off by default and turns on with a period", async () => {
    renderIt();
    const toggle = await screen.findByRole("switch", { name: "Vencer la sesión de los equipos" });
    expect(toggle).not.toBeChecked();
    await userEvent.click(toggle);
    const days = screen.getByRole("spinbutton", { name: "Días desde el último inicio de sesión" });
    expect(days).toHaveValue(30);
    await userEvent.clear(days);
    await userEvent.type(days, "7");
    expect(await screen.findByText(/2 equipos quedarían con la sesión vencida/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Guardar vencimiento" }));
    expect(systemApi.updateSessionExpiry).toHaveBeenCalledWith(7);
  });

  it("refuses a period out of range", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("switch", { name: "Vencer la sesión de los equipos" }));
    const days = screen.getByRole("spinbutton", { name: "Días desde el último inicio de sesión" });
    await userEvent.clear(days);
    await userEvent.type(days, "200");
    expect(screen.getByRole("button", { name: "Guardar vencimiento" })).toBeDisabled();
  });

  it("turns it off", async () => {
    systemApi.getSessionExpiry.mockResolvedValue({ data: { days: 14, devices: 6, expired: 1, would_expire: 1 } });
    renderIt();
    const toggle = await screen.findByRole("switch", { name: "Vencer la sesión de los equipos" });
    expect(toggle).toBeChecked();
    expect(screen.getByText(/1 equipo tiene la sesión vencida/)).toBeInTheDocument();
    await userEvent.click(toggle);
    await userEvent.click(screen.getByRole("button", { name: "Guardar vencimiento" }));
    expect(systemApi.updateSessionExpiry).toHaveBeenCalledWith(null);
  });
});
