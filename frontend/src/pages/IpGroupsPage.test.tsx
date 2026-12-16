import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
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
  addDomain: vi.fn(),
  deleteDomain: vi.fn(),
  updateDomain: vi.fn(),
  resolve: vi.fn(),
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
  api.addDomain.mockResolvedValue({ data: {} });
  api.deleteDomain.mockResolvedValue({ data: {} });
  api.resolve.mockResolvedValue({ data: { queued: 1 } });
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

const WITH_DOMAINS: IpGroup = {
  ...RESOURCE,
  domain_count: 2,
  domains: [
    {
      id: 21,
      ip_group_id: 1,
      name: "intranet.empresa.com",
      wildcard: false,
      protocol: null,
      port_start: null,
      port_end: null,
      port_label: null,
      label: null,
      resolved_ips: ["10.22.26.7", "2001:db8::7"],
      resolved_at: "2026-12-16T11:00:00+00:00",
      last_attempt_at: "2026-12-16T11:05:00+00:00",
      next_resolve_at: "2026-12-16T11:06:00+00:00",
      last_error: "SERVFAIL: el DNS no pudo resolverlo",
      created_at: "2026-12-16T10:00:00+00:00",
    },
    {
      id: 22,
      ip_group_id: 1,
      name: "*.empresa.local",
      wildcard: true,
      protocol: "tcp",
      port_start: 443,
      port_end: 443,
      port_label: "tcp/443",
      label: null,
      resolved_ips: [],
      resolved_at: null,
      last_attempt_at: null,
      next_resolve_at: null,
      last_error: null,
      created_at: "2026-12-16T10:00:00+00:00",
    },
  ],
};

describe("Recursos: destinos por dominio", () => {
  it("adds a domain destination", async () => {
    await openResource();
    await userEvent.click(screen.getByRole("button", { name: "Dominio" }));
    await userEvent.type(screen.getByLabelText("Dominio"), "intranet.empresa.com");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(api.addDomain).toHaveBeenCalledWith(1, { name: "intranet.empresa.com", label: null });
    expect(api.addEntry).not.toHaveBeenCalled();
  });

  it("adds a wildcard limited to a port", async () => {
    await openResource();
    await userEvent.click(screen.getByRole("button", { name: "Dominio" }));
    await userEvent.type(screen.getByLabelText("Dominio"), "*.empresa.local");
    await userEvent.type(screen.getByLabelText("Puerto"), "443");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(api.addDomain).toHaveBeenCalledWith(1, {
      name: "*.empresa.local",
      protocol: "tcp",
      port_start: 443,
      port_end: 443,
      label: null,
    });
  });

  it("explains a URL is not a domain", async () => {
    await openResource();
    await userEvent.click(screen.getByRole("button", { name: "Dominio" }));
    await userEvent.type(screen.getByLabelText("Dominio"), "https://intranet.empresa.com/login");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(await screen.findByText(/Dominio inválido/)).toBeInTheDocument();
    expect(api.addDomain).not.toHaveBeenCalled();
  });

  it("shows the resolved IPs, when and the last error", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    await openResource();
    const row = await screen.findByTestId("domain-21");
    expect(within(row).getByText("intranet.empresa.com")).toBeInTheDocument();
    expect(within(row).getByText("10.22.26.7")).toBeInTheDocument();
    expect(within(row).getByText("2001:db8::7")).toBeInTheDocument();
    expect(within(row).getByText(/IPv6: se muestra pero no se aplica/)).toBeInTheDocument();
    expect(within(row).getByText(/^Resuelto: /)).toBeInTheDocument();
    expect(within(row).getByRole("alert")).toHaveTextContent("Último error: SERVFAIL: el DNS no pudo resolverlo");
    expect(within(row).getByRole("alert")).toHaveTextContent("Se mantienen las últimas IP buenas");
  });

  it("marks a wildcard as DNS only and explains it", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    await openResource();
    const row = await screen.findByTestId("domain-22");
    expect(within(row).getByText("Solo DNS")).toBeInTheDocument();
    expect(within(row).getByText(/no abre nada por sí solo/)).toBeInTheDocument();
  });

  it("asks the hub to resolve now", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    await openResource();
    await userEvent.click(await screen.findByRole("button", { name: "Resolver ahora" }));
    expect(api.resolve).toHaveBeenCalledWith(1);
    expect(await screen.findByText("Pedido: el hub lo resuelve en hasta 30 s.")).toBeInTheDocument();
  });

  it("removes a domain after confirming", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    await openResource();
    await userEvent.click(await screen.findByRole("button", { name: "Eliminar intranet.empresa.com" }));
    await userEvent.click(await screen.findByRole("button", { name: "Quitar destino" }));
    expect(api.deleteDomain).toHaveBeenCalledWith(1, 21);
  });

  it("counts IPs and domains as destinations", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    renderPage();
    const row = (await screen.findByRole("button", { name: "Servidores" })).closest("tr")!;
    expect(within(row).getByText("3")).toBeInTheDocument();
  });

  it("adds a domain trusting private IPs from public DNS, with a warning", async () => {
    await openResource();
    await userEvent.click(screen.getByRole("button", { name: "Dominio" }));
    await userEvent.type(screen.getByLabelText("Dominio"), "erp.empresa.com");
    await userEvent.click(screen.getByRole("checkbox", { name: "Confiar en IP privadas del DNS público" }));
    expect(screen.getByRole("note")).toHaveTextContent("cualquiera que controle el dominio");
    await userEvent.click(screen.getByRole("button", { name: "Agregar destino" }));
    expect(api.addDomain).toHaveBeenCalledWith(1, { name: "erp.empresa.com", label: null, trust_public_private: true });
  });

  it("shows the addresses that were not applied and the ones dropped after 24 h", async () => {
    const d = WITH_DOMAINS.domains![0];
    api.list.mockResolvedValue({
      data: [{ ...WITH_DOMAINS, domains: [{ ...d, dropped: [{ ip: "169.254.169.254", reason: "link_local" }, { ip: "10.0.0.9", reason: "private_public_dns" }] },
        { ...d, id: 23, name: "viejo.empresa.com", resolved_ips: [], resolved_at: null, dropped: [{ ip: "203.0.113.9", reason: "stale" }] }] }],
    });
    await openResource();
    const row = await screen.findByTestId("domain-21");
    expect(within(row).getByText(/No aplicadas: 169.254.169.254 \(link-local \/ metadatos\), 10.0.0.9 \(IP privada del DNS público\)/)).toBeInTheDocument();
    const old = screen.getByTestId("domain-23");
    expect(within(old).getByText("Descartadas tras 24 h sin respuesta: 203.0.113.9")).toBeInTheDocument();
  });

  it("turns trusting private IPs on for an existing domain", async () => {
    api.list.mockResolvedValue({ data: [WITH_DOMAINS] });
    api.updateDomain.mockResolvedValue({ data: {} });
    await openResource();
    const row = await screen.findByTestId("domain-21");
    await userEvent.click(within(row).getByRole("checkbox", { name: "Confiar en IP privadas del DNS público" }));
    expect(api.updateDomain).toHaveBeenCalledWith(1, 21, { trust_public_private: true });
  });
});
