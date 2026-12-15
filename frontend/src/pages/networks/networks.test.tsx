import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Network } from "@/types/network";
import { NetworksPage } from "./NetworksPage";

const networksApi = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  apply: vi.fn(),
  addPeer: vi.fn(),
  removePeer: vi.fn(),
}));
const peersApi = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock("@/api/networks", () => ({ networksApi, peersApi }));

const NETWORKS: Network[] = [
  {
    id: 1, name: "LAN Server", subnet: "10.22.26.0/24", description: null, network_type: "lan",
    is_default: true, nat_enabled: true, peer_id: null, gateway_ip: null, peer_count: 0, peers: [],
  },
  {
    id: 2, name: "Planta", subnet: "192.168.207.0/24", description: "Sucursal Rosario", network_type: "lan",
    is_default: false, nat_enabled: false, peer_id: 4, gateway_ip: null, peer_count: 1,
    peers: [{ id: 4, name: "sucursal-rosario", peer_type: "branch_office", device_type: "router", assigned_ip: "100.169.0.30/32" }],
  },
  {
    id: 3, name: "Túnel", subnet: "10.9.0.0/24", description: null, network_type: "vpn",
    is_default: false, nat_enabled: true, peer_id: null, gateway_ip: "10.9.0.1", peer_count: 0, peers: [],
  },
];

const PEERS = [
  { id: 4, name: "sucursal-rosario", peer_type: "branch_office", device_type: "router", assigned_ip: "100.169.0.30/32", is_system: false },
  { id: 5, name: "lucia-laptop", peer_type: "roadwarrior", device_type: "laptop", assigned_ip: "100.169.0.14/32", is_system: false },
  { id: 6, name: "sucursal-rosario-2", peer_type: "branch_office", device_type: "router", assigned_ip: "100.169.0.31/32", is_system: false },
];

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <NetworksPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const rows = () => screen.getAllByRole("row").slice(1); // minus header

beforeEach(() => {
  Object.values(networksApi).forEach((f) => f.mockReset());
  Object.values(peersApi).forEach((f) => f.mockReset());
  networksApi.list.mockResolvedValue({ data: NETWORKS });
  networksApi.update.mockResolvedValue({ data: {} });
  networksApi.delete.mockResolvedValue({ data: {} });
  networksApi.apply.mockResolvedValue({ data: { status: "applied" } });
  networksApi.addPeer.mockResolvedValue({ data: {} });
  peersApi.list.mockResolvedValue({ data: PEERS });
});

describe("Redes", () => {
  it("lists networks with their subnet and gateway", async () => {
    renderPage();
    expect(await screen.findByText("Planta")).toBeInTheDocument();
    expect(rows()).toHaveLength(3);
    expect(screen.getByText("192.168.207.0/24")).toBeInTheDocument();
    expect(screen.getByText("10.9.0.1")).toBeInTheDocument();
  });

  it("filters the list from the summary tiles", async () => {
    renderPage();
    await screen.findByText("Planta");
    const stats = within(screen.getByRole("group", { name: "Resumen de redes" }));
    expect(stats.getByRole("button", { name: "Redes: 3" })).toBeInTheDocument();

    await userEvent.click(stats.getByRole("button", { name: "VPN: 1" }));
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("Túnel")).toBeInTheDocument();
  });

  it("searches by name or subnet", async () => {
    renderPage();
    await screen.findByText("Planta");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar redes" }), "192.168");
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("Planta")).toBeInTheDocument();
  });

  it("opens the network detail with its three tabs", async () => {
    renderPage();
    await screen.findByText("Planta");
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de Planta" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("region", { name: "Detalle de Planta" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Resumen" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Gateway" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Equipos" })).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("tab", { name: "Equipos" }));
    expect(await within(dialog).findByText("sucursal-rosario")).toBeInTheDocument();
  });

  it("toggles NAT from the row", async () => {
    renderPage();
    await screen.findByText("Planta");
    await userEvent.click(screen.getByRole("switch", { name: "NAT de Planta" }));
    expect(networksApi.update).toHaveBeenCalledWith(2, { nat_enabled: true });
  });

  it("marks a network for devices in quarantine", async () => {
    renderPage();
    await screen.findByText("Planta");
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de Planta" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("switch", { name: "Red de remediación: Planta" }));
    expect(networksApi.update).toHaveBeenCalledWith(2, { remediation: true });
  });

  it("asks before deleting a network", async () => {
    renderPage();
    await screen.findByText("Túnel");
    await userEvent.click(screen.getByRole("button", { name: "Eliminar Túnel" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Túnel");
    expect(networksApi.delete).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar red" }));
    expect(networksApi.delete).toHaveBeenCalledWith(3);
  });
});

describe("Failover de rutas", () => {
  it("picks a backup site for a network", async () => {
    renderPage();
    await screen.findByText("Planta");
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de Planta" }));
    const dialog = within(screen.getByRole("dialog"));
    await userEvent.click(dialog.getByRole("tab", { name: "Gateway" }));
    const backup = dialog.getByRole("combobox", { name: "Sitio de respaldo de Planta" });
    expect(within(backup).queryByRole("option", { name: /^sucursal-rosario$/ })).toBeNull(); // not the primary
    expect(within(backup).queryByRole("option", { name: /lucia-laptop/ })).toBeNull(); // only sites
    await userEvent.selectOptions(backup, "6");
    expect(networksApi.update).toHaveBeenCalledWith(2, { backup_peer_id: 6 });
  });

  it("shows when a network is on its backup site", async () => {
    networksApi.list.mockResolvedValue({
      data: NETWORKS.map((n) => (n.id === 2
        ? { ...n, peer_id: 6, backup_peer_id: 6, failover_from_peer_id: 4, failover_at: "2026-12-15T12:00:00" }
        : n)),
    });
    renderPage();
    await screen.findByText("Planta");
    expect(screen.getByText("En respaldo")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de Planta" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/Usando el sitio de respaldo «sucursal-rosario-2»/)).toBeInTheDocument();
    expect(dialog.getByText(/«sucursal-rosario» no tiene conexión/)).toBeInTheDocument();
  });
});
