import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PeerGroup } from "@/types/network";
import { GroupsPage } from "./GroupsPage";

const groupsApi = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  addMembers: vi.fn(),
  removeMember: vi.fn(),
  getMembers: vi.fn(),
  getNetworks: vi.fn(),
  assignNetwork: vi.fn(),
  removeNetwork: vi.fn(),
}));
const networksApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn() }));
const peersApi = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock("@/api/networks", () => ({ groupsApi, networksApi }));
vi.mock("@/api/peers", () => ({ peersApi }));

const GROUPS: PeerGroup[] = [
  { id: 1, name: "All", description: "Todos los equipos", member_count: 4 },
  { id: 10, name: "Soporte", description: "Soporte técnico", member_count: 2 },
  { id: 11, name: "Ventas", description: null, member_count: 0 },
];

const MEMBERS = [
  { peer_id: 2, peer_name: "lucia-laptop", peer_type: "roadwarrior", assigned_ip: "100.169.0.14/32" },
  { peer_id: 3, peer_name: "sucursal-rosario", peer_type: "branch_office", assigned_ip: "100.169.0.30/32" },
];

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <GroupsPage />
    </QueryClientProvider>,
  );
}

const rows = () => screen.getAllByRole("row").slice(1); // minus header

beforeEach(() => {
  Object.values(groupsApi).forEach((f) => f.mockReset());
  Object.values(networksApi).forEach((f) => f.mockReset());
  Object.values(peersApi).forEach((f) => f.mockReset());
  groupsApi.list.mockResolvedValue({ data: GROUPS });
  groupsApi.getMembers.mockResolvedValue({ data: MEMBERS });
  groupsApi.getNetworks.mockResolvedValue({ data: [] });
  groupsApi.delete.mockResolvedValue({ data: {} });
  networksApi.list.mockResolvedValue({
    data: [{ id: 5, name: "LAN Server", subnet: "10.22.26.0/24", network_type: "lan", peer_id: 3 }],
  });
  peersApi.list.mockResolvedValue({
    data: [
      { id: 1, name: "srv", is_system: true, peer_type: "server", assigned_ip: "100.169.0.1/32" },
      { id: 2, name: "lucia-laptop", is_system: false, peer_type: "roadwarrior", assigned_ip: "100.169.0.14/32" },
      { id: 9, name: "pedro-movil", is_system: false, peer_type: "roadwarrior", assigned_ip: "100.169.0.15/32" },
    ],
  });
});

describe("Grupos", () => {
  it("lists groups with their equipment count", async () => {
    renderPage();
    expect(await screen.findByText("Soporte")).toBeInTheDocument();
    expect(rows()).toHaveLength(3);
    expect(screen.getByText("2 equipos")).toBeInTheDocument();
    expect(screen.getByText("0 equipos")).toBeInTheDocument();
  });

  it("filters the list from the summary tiles", async () => {
    renderPage();
    await screen.findByText("Soporte");
    const stats = within(screen.getByRole("group", { name: "Resumen de grupos" }));
    expect(stats.getByRole("button", { name: "Grupos: 3" })).toBeInTheDocument();

    await userEvent.click(stats.getByRole("button", { name: "Sin equipos: 1" }));
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("Ventas")).toBeInTheDocument();
  });

  it("searches by name or description", async () => {
    renderPage();
    await screen.findByText("Soporte");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar grupos" }), "técnico");
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("Soporte")).toBeInTheDocument();
  });

  it("opens the group detail with its three tabs", async () => {
    renderPage();
    await screen.findByText("Soporte");
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de Soporte" }));

    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("region", { name: "Detalle de Soporte" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Miembros" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Redes" })).toBeInTheDocument();
    expect(within(dialog).getByRole("tab", { name: "Accesos" })).toBeInTheDocument();
    expect(await within(dialog).findByText("lucia-laptop")).toBeInTheDocument();
  });

  it("lists only the peers that are not members yet", async () => {
    renderPage();
    await screen.findByText("Soporte");
    await userEvent.click(screen.getByRole("button", { name: "Agregar equipos a Soporte" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("checkbox", { name: /pedro-movil/ })).toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: /lucia-laptop/ })).toBeNull();
    expect(within(dialog).queryByRole("checkbox", { name: /srv/ })).toBeNull();
  });

  it("asks before deleting a group", async () => {
    renderPage();
    await screen.findByText("Ventas");
    await userEvent.click(screen.getByRole("button", { name: "Eliminar Ventas" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Ventas");
    expect(groupsApi.delete).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar grupo" }));
    expect(groupsApi.delete).toHaveBeenCalledWith(11);
  });
});
