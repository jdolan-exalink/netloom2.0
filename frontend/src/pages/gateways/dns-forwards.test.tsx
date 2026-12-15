import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DnsForwards } from "./DnsForwards";

const api = vi.hoisted(() => ({ forwards: vi.fn(), addForward: vi.fn(), updateForward: vi.fn(), deleteForward: vi.fn() }));
vi.mock("@/api/gateways", () => ({ gatewaysApi: api }));
const groupsApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/networks", () => ({ groupsApi }));

function renderIt(dnsEnabled = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><DnsForwards dnsEnabled={dnsEnabled} /></QueryClientProvider>);
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.forwards.mockResolvedValue({
    data: [{ id: 1, domain: "corp.local", servers: ["10.10.10.53"], group_ids: [7], enabled: true }],
  });
  api.addForward.mockResolvedValue({ data: {} });
  api.deleteForward.mockResolvedValue({ data: {} });
  api.updateForward.mockResolvedValue({ data: {} });
  groupsApi.list.mockResolvedValue({ data: [{ id: 7, name: "Soporte", description: null, member_count: 3 }] });
});

describe("Split DNS", () => {
  it("lists the rules with their groups", async () => {
    renderIt();
    const table = await screen.findByRole("table", { name: "Reenvíos por dominio" });
    expect(within(table).getByText("corp.local")).toBeInTheDocument();
    expect(within(table).getByText("10.10.10.53")).toBeInTheDocument();
    expect(within(table).getByText("Soporte")).toBeInTheDocument();
  });

  it("adds a rule for a group", async () => {
    renderIt();
    await screen.findByText("corp.local");
    await userEvent.type(screen.getByLabelText("Dominio a reenviar"), "ventas.local");
    await userEvent.type(screen.getByLabelText("Servidores DNS"), "10.0.0.53, 10.0.0.54");
    await userEvent.click(screen.getByRole("checkbox", { name: "Soporte" }));
    await userEvent.click(screen.getByRole("button", { name: "Agregar reenvío" }));
    expect(api.addForward).toHaveBeenCalledWith({ domain: "ventas.local", servers: ["10.0.0.53", "10.0.0.54"], group_ids: [7] });
  });

  it("pauses and deletes a rule", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("switch", { name: "Reenvío de corp.local activo" }));
    expect(api.updateForward).toHaveBeenCalledWith(1, { enabled: false });
    await userEvent.click(screen.getByRole("button", { name: "Borrar el reenvío de corp.local" }));
    expect(api.deleteForward).toHaveBeenCalledWith(1);
  });

  it("warns when the internal DNS is off", async () => {
    renderIt(false);
    expect(await screen.findByText(/Prendé el DNS interno/)).toBeInTheDocument();
  });
});
