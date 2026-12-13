import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MapEdge, MapNode } from "@/lib/topologyLayout";
import type { Topology } from "@/types/topology";
import { MapPage } from "./MapPage";

// React Flow needs a real layout engine; the page logic is tested through a stand-in canvas.
vi.mock("./MapCanvas", () => ({
  MapCanvas: ({ nodes, onSelect }: { nodes: MapNode[]; edges: MapEdge[]; onSelect: (n: MapNode) => void }) => (
    <div data-testid="canvas">
      {nodes.map((n) => (
        <button key={n.id} type="button" data-node={n.id} data-highlight={String(n.data.highlight)} onClick={() => onSelect(n)}>
          {n.data.label}
        </button>
      ))}
    </div>
  ),
}));
vi.mock("@/components/home/SetupChecklist", () => ({ SetupChecklist: () => null }));
vi.mock("@/pages/DashboardPage", () => ({ DashboardPage: () => <p>tráfico 1.x</p> }));

const api = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock("@/api/topology", () => ({ topologyApi: api }));

function topo(over: Partial<Topology> = {}): Topology {
  return {
    server: { endpoint: "vpn.example.test", address: "100.169.0.1/16", firewall_enabled: true },
    sites: [{ id: 30, name: "Sucursal Rosario", is_enabled: true, online: true, last_handshake: 1, network_ids: [1] }],
    networks: [{ id: 1, name: "LAN Rosario", subnet: "192.168.10.0/24", site_id: 30 }],
    devices: [
      { id: 11, name: "ana-laptop", owner: "ana", device_type: "laptop", assigned_ip: "100.169.0.11/32", is_enabled: true, online: true, last_handshake: 1, config_state: "applied", group_ids: [100], reach: [1] },
      { id: 12, name: "pedro-movil", owner: "pedro", device_type: "android", assigned_ip: "100.169.0.15/32", is_enabled: true, online: false, last_handshake: 0, config_state: "pending", group_ids: [], reach: [] },
    ],
    groups: [{ id: 100, name: "Soporte", device_ids: [11], reach: [1] }],
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <MapPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => api.get.mockReset());

describe("Mapa", () => {
  it("draws the server, sites, LANs and devices with a summary", async () => {
    api.get.mockResolvedValue({ data: topo() });
    renderPage();
    expect(await screen.findByRole("button", { name: "ana-laptop" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sucursal Rosario" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "LAN Rosario" })).toBeInTheDocument();
    const summary = screen.getByRole("region", { name: "Resumen" });
    expect(within(summary).getByText("Equipos conectados").parentElement).toHaveTextContent("1/ 2");
    expect(within(summary).getByText("Cambios sin aplicar").parentElement).toHaveTextContent("1");
  });

  it("highlights what a group reaches", async () => {
    api.get.mockResolvedValue({ data: topo() });
    renderPage();
    await screen.findByRole("button", { name: "ana-laptop" });
    await userEvent.click(screen.getByRole("button", { name: /Soporte/ }));
    expect(await screen.findByRole("button", { name: "ana-laptop" })).toHaveAttribute("data-highlight", "true");
    expect(screen.getByRole("button", { name: "pedro-movil" })).toHaveAttribute("data-highlight", "false");
  });

  it("explains a device: state and what it reaches", async () => {
    api.get.mockResolvedValue({ data: topo() });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "ana-laptop" }));
    const panel = screen.getByRole("region", { name: "Detalle de ana-laptop" });
    expect(within(panel).getByText("LAN Rosario")).toBeInTheDocument();
    expect(within(panel).getByText(/Grupo Soporte/)).toBeInTheDocument();
  });

  it("warns that everyone reaches everything when the firewall is off", async () => {
    api.get.mockResolvedValue({ data: topo({ server: { endpoint: "vpn.example.test", address: "x", firewall_enabled: false } }) });
    renderPage();
    expect(await screen.findByText(/Firewall desactivado/)).toBeInTheDocument();
  });

  it("shows a getting-started hint on an empty install", async () => {
    api.get.mockResolvedValue({ data: topo({ sites: [], networks: [], devices: [], groups: [] }) });
    renderPage();
    expect(await screen.findByText(/Todavía no hay equipos ni sitios/)).toBeInTheDocument();
  });
});
