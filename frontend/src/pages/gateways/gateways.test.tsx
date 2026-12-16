import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { DnsPage } from "@/pages/dns/DnsPage";
import { GatewaysPage } from "./GatewaysPage";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  setExit: vi.fn(),
  dns: vi.fn(),
  updateDns: vi.fn(),
  records: vi.fn(),
  addRecord: vi.fn(),
  deleteRecord: vi.fn(),
}));
vi.mock("@/api/gateways", () => ({ gatewaysApi: api }));

const GW = {
  sites: [{ peer_id: 30, name: "planta", address: "100.169.0.30/32", online: true, subnets: ["10.10.0.0/24"], networks: [] }],
  exit_peer_id: null,
  exit_candidates: [
    { peer_id: 30, name: "planta", peer_type: "branch_office", online: true },
    { peer_id: 31, name: "deposito", peer_type: "branch_office", online: false },
  ],
};

function renderPage(page: ReactElement = <GatewaysPage />) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        {page}
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.get.mockResolvedValue({ data: GW });
  api.dns.mockResolvedValue({ data: { enabled: true, domain: "netloom", upstream: null, hub_ip: "100.169.0.1" } });
  api.records.mockResolvedValue({
    data: [
      { id: null, name: "hub", fqdn: "hub.netloom", address: "100.169.0.1", source: "hub" },
      { id: 4, name: "nas", fqdn: "nas.netloom", address: "10.0.0.5", source: "custom" },
    ],
  });
});

describe("Gateways and DNS", () => {
  it("lists sites with the LANs they publish", async () => {
    renderPage();
    const sites = await screen.findByRole("region", { name: /Sitios que publican redes/ });
    expect(await within(sites).findByText("10.10.0.0/24")).toBeInTheDocument();
    expect(within(sites).getByRole("link", { name: "planta" })).toHaveAttribute("href", "/peers/30");
  });

  it("asks before sending internet through a site, then applies it", async () => {
    api.setExit.mockResolvedValue({ data: { ...GW, exit_peer_id: 30 } });
    renderPage();
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Salen por" }), "30");
    expect(api.setExit).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog", { name: "¿Sacar internet por planta?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Aplicar" }));
    expect(api.setExit).toHaveBeenCalledWith(30);
  });

  it("warns when the chosen exit is offline", async () => {
    api.get.mockResolvedValue({ data: { ...GW, exit_peer_id: 31 } });
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("deposito está sin conexión");
  });

  it("sends DNS to its own page", async () => {
    renderPage();
    await screen.findByRole("region", { name: /Sitios que publican redes/ });
    expect(screen.queryByRole("heading", { name: "DNS interno" })).toBeNull();
    expect(screen.getByRole("link", { name: "Ir a DNS" })).toHaveAttribute("href", "/dns");
  });

  it("only custom names can be deleted, after confirming", async () => {
    api.deleteRecord.mockResolvedValue({});
    renderPage(<DnsPage />);
    await screen.findByText("nas.netloom");
    expect(screen.queryByRole("button", { name: "Eliminar hub.netloom" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Eliminar nas.netloom" }));
    const dialog = await screen.findByRole("dialog", { name: "¿Eliminar nas.netloom?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar" }));
    expect(api.deleteRecord).toHaveBeenCalledWith(4);
  });

  it("adds a name and saves the domain", async () => {
    api.addRecord.mockResolvedValue({ data: {} });
    api.updateDns.mockResolvedValue({ data: { enabled: true, domain: "corp", upstream: "1.1.1.1", hub_ip: "100.169.0.1" } });
    renderPage(<DnsPage />);
    expect(screen.getByRole("heading", { level: 1, name: "DNS" })).toBeInTheDocument();
    await userEvent.type(await screen.findByRole("textbox", { name: /Nombre nuevo/ }), "impresora");
    await userEvent.type(screen.getByPlaceholderText("10.0.0.5"), "10.0.0.9");
    await userEvent.click(screen.getByRole("button", { name: "Agregar" }));
    expect(api.addRecord).toHaveBeenCalledWith("impresora", "10.0.0.9");
    const domain = screen.getByRole("textbox", { name: "Dominio" });
    await userEvent.clear(domain);
    await userEvent.type(domain, "corp");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(api.updateDns).toHaveBeenCalledWith({ domain: "corp", upstream: "" });
  });
});
