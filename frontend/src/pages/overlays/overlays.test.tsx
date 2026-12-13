import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Overlay, OverlayList } from "@/api/overlays";
import { OverlaysPage } from "./OverlaysPage";

const api = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  enable: vi.fn(),
  disable: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("@/api/overlays", () => ({ overlaysApi: api }));

const me = vi.hoisted(() => ({ role: "admin" }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, username: "admin", is_admin: true, role: me.role } }),
}));

function overlay(o: Partial<Overlay>): Overlay {
  return {
    id: 1, name: "Clientes", interface_name: "wg1", subnet: "10.60.0.0/24", address: "10.60.0.1/24",
    listen_port: 51821, public_key: "pub", mtu: 1420, dns: null, endpoint: null,
    effective_endpoint: "vpn.example.com", enabled: true, isolated: true, description: null, peer_count: 0,
    is_up: null, created_at: null, updated_at: null, ...o,
  };
}

const LIST: OverlayList = {
  default: { name: "default", interface_name: "wg0", subnet: "100.169.0.0/16", address: "100.169.0.1/16",
    listen_port: 51820, endpoint: "vpn.example.com", peer_count: 12 },
  overlays: [overlay({}), overlay({ id: 2, name: "Lab", interface_name: "wg2", subnet: "10.61.0.0/24",
    listen_port: 51822, isolated: false, peer_count: 3 })],
  suggested_interface: "wg3",
  suggested_port: 51823,
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <OverlaysPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  // Radix Switch measures itself; jsdom has no ResizeObserver.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: LIST });
  me.role = "admin";
});

describe("VPN networks (overlays)", () => {
  it("shows the main network and the extra ones with their port and isolation", async () => {
    renderPage();
    const main = await screen.findByRole("region", { name: "Red principal" });
    expect(within(main).getByText("wg0")).toBeInTheDocument();
    expect(within(main).getByText("vpn.example.com:51820")).toBeInTheDocument();
    const list = screen.getByRole("region", { name: "Redes adicionales" });
    expect(within(list).getByText("vpn.example.com:51821/udp")).toBeInTheDocument();
    expect(within(list).getByText("Aislada")).toBeInTheDocument();
    expect(within(list).getByText("Ve la red principal")).toBeInTheDocument();
  });

  it("creates a network with an auto-assigned interface and port", async () => {
    api.create.mockResolvedValue({ data: overlay({ id: 3 }) });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Nueva red" }));
    const dialog = await screen.findByRole("dialog", { name: "Nueva red VPN" });
    expect(within(dialog).getByPlaceholderText("wg3")).toBeInTheDocument();
    expect(within(dialog).getByPlaceholderText("51823")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Nombre" }), "Proveedores");
    await userEvent.type(within(dialog).getByPlaceholderText("10.60.0.0/24"), "10.62.0.0/24");
    await userEvent.click(within(dialog).getByRole("button", { name: "Crear red" }));
    expect(api.create).toHaveBeenCalledWith(expect.objectContaining({
      name: "Proveedores", subnet: "10.62.0.0/24", interface_name: null, listen_port: null, isolated: true,
    }));
  });

  it("shows the server's error when the subnet clashes", async () => {
    api.create.mockRejectedValue({ response: { data: { detail: "La subred se solapa con la red Lab" } } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Nueva red" }));
    const dialog = await screen.findByRole("dialog", { name: "Nueva red VPN" });
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Nombre" }), "X");
    await userEvent.type(within(dialog).getByPlaceholderText("10.60.0.0/24"), "10.61.0.0/25");
    await userEvent.click(within(dialog).getByRole("button", { name: "Crear red" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("se solapa con la red Lab");
  });

  it("edits without touching the fixed subnet and interface", async () => {
    api.update.mockResolvedValue({ data: overlay({ name: "Clientes VIP" }) });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Clientes" }));
    const dialog = await screen.findByRole("dialog", { name: "Editar Clientes" });
    expect(within(dialog).getByDisplayValue("10.60.0.0/24")).toBeDisabled();
    const name = within(dialog).getByRole("textbox", { name: "Nombre" });
    await userEvent.clear(name);
    await userEvent.type(name, "Clientes VIP");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.update).toHaveBeenCalledWith(1, expect.objectContaining({ name: "Clientes VIP", listen_port: 51821 }));
    expect(api.update.mock.calls[0][1]).not.toHaveProperty("subnet");
  });

  it("turns a network off", async () => {
    api.disable.mockResolvedValue({ data: overlay({ enabled: false }) });
    renderPage();
    await userEvent.click(await screen.findByRole("switch", { name: "Activar o desactivar Clientes" }));
    expect(api.disable).toHaveBeenCalledWith(1);
  });

  it("asks before deleting and shows the refusal when devices remain", async () => {
    api.remove.mockRejectedValue({ response: { status: 409, data: { detail: "La red tiene equipos" } } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Eliminar Lab" }));
    const dialog = await screen.findByRole("dialog", { name: "¿Eliminar la red Lab?" });
    expect(dialog).toHaveTextContent("Tiene 3 equipo(s)");
    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar" }));
    expect(api.remove).toHaveBeenCalledWith(2);
    expect(await screen.findByRole("alert")).toHaveTextContent("La red tiene equipos");
  });

  it("is read-only for operators", async () => {
    me.role = "operator";
    renderPage();
    await screen.findByRole("region", { name: "Redes adicionales" });
    expect(screen.queryByRole("button", { name: "Nueva red" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Editar Clientes" })).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Activar o desactivar Clientes" })).toBeDisabled();
  });
});
