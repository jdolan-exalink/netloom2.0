import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { IpGroup } from "@/types/ip-group";
import { IpGroupsPage } from "./IpGroupsPage";

const RESOURCE: IpGroup = {
  id: 1,
  name: "Servidores",
  network_id: 1,
  network_name: "LAN Server",
  subnet: "10.22.26.0/24",
  description: null,
  entry_count: 1,
  entries: [
    {
      id: 5,
      ip_group_id: 1,
      ip_address: "10.22.26.5",
      protocol: null,
      port_start: null,
      port_end: null,
      port_label: null,
      label: "db",
      created_at: "2026-01-01T00:00:00",
    },
  ],
  created_at: "2026-01-01T00:00:00",
  updated_at: "2026-01-01T00:00:00",
};

const api = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  delete: vi.fn(),
  addEntry: vi.fn(),
  updateEntry: vi.fn(),
  deleteEntry: vi.fn(),
}));
vi.mock("@/api/ip-groups", () => ({ ipGroupsApi: api }));
vi.mock("@/api/networks", () => ({
  networksApi: {
    list: () => Promise.resolve({ data: [{ id: 1, name: "LAN Server", subnet: "10.22.26.0/24" }] }),
  },
}));

vi.mock("@/api/access", () => ({
  accessApi: {
    enforcement: () =>
      Promise.resolve({ data: { firewall_enabled: true, mesh_enabled: true, mesh_agents: 3, filtering_agents: 2 } }),
  },
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/ip-groups"]}>
        <IpGroupsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: [RESOURCE] });
  api.addEntry.mockResolvedValue({ data: {} });
});

async function openResource() {
  renderPage();
  await userEvent.click(await screen.findByRole("button", { name: "Servidores" }));
}

describe("Recursos", () => {
  it("shows a full-IP destination as open on every port", async () => {
    await openResource();
    expect(await screen.findByText("10.22.26.5")).toBeInTheDocument();
    expect(screen.getByText("todos los puertos")).toBeInTheDocument();
  });

  it("adds a full IP destination", async () => {
    await openResource();
    await userEvent.type(screen.getByLabelText("IP o CIDR"), "10.22.26.9");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(api.addEntry).toHaveBeenCalledWith(1, { ip_address: "10.22.26.9", label: null });
  });

  it("adds a destination limited to a port and protocol", async () => {
    await openResource();
    await userEvent.type(screen.getByLabelText("IP o CIDR"), "10.22.26.9");
    await userEvent.type(screen.getByLabelText("Puerto"), "5432");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(api.addEntry).toHaveBeenCalledWith(1, {
      ip_address: "10.22.26.9",
      protocol: "tcp",
      port_start: 5432,
      port_end: 5432,
      label: null,
    });
  });

  it("explains an invalid port instead of failing silently", async () => {
    await openResource();
    await userEvent.type(screen.getByLabelText("IP o CIDR"), "10.22.26.9");
    await userEvent.type(screen.getByLabelText("Puerto"), "abc");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(await screen.findByText("El puerto debe ser un número")).toBeInTheDocument();
    expect(api.addEntry).not.toHaveBeenCalled();
  });
});
