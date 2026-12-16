import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AccessMatrix } from "@/types/access";
import { AccessPage } from "./AccessPage";

const MATRIX: AccessMatrix = {
  firewall_enabled: true,
  groups: [
    { id: 1, name: "Soporte", device_count: 2 },
    { id: 2, name: "Ventas", device_count: 2 },
  ],
  networks: [
    { id: 10, name: "LAN Planta", subnet: "10.10.10.0/24", site_name: "Planta" },
    { id: 20, name: "Oficina Central", subnet: "10.1.1.0/24", site_name: null },
  ],
  cells: [{ group_id: 1, network_id: 10, action: "allow" }],
};

const api = vi.hoisted(() => ({ matrix: vi.fn(), apply: vi.fn(), check: vi.fn(), enforcement: vi.fn() }));
vi.mock("@/api/access", () => ({ accessApi: api }));
vi.mock("@/api/posture-checks", () => ({
  postureChecksApi: {
    list: () => Promise.resolve({ data: [
      { id: 5, org_id: 1, name: "Firewall", description: null, min_os: {}, disk_encryption: false, antivirus: false,
        firewall: true, managed: false, rule_count: 0, failing_devices: 0 },
      { id: 6, org_id: 1, name: "Disco", description: null, min_os: {}, disk_encryption: true, antivirus: false,
        firewall: false, managed: false, rule_count: 0, failing_devices: 0 },
    ] }),
  },
}));
vi.mock("@/api/peers", () => ({
  peersApi: {
    list: () =>
      Promise.resolve({
        data: [
          { id: 7, name: "lucia-laptop", peer_type: "roadwarrior", is_system: false },
          { id: 8, name: "srv", peer_type: "server", is_system: true },
        ],
      }),
  },
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <AccessPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const cell = (group: string, network: string) => screen.getByRole("button", { name: `${group} → ${network}` });

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.matrix.mockResolvedValue({ data: MATRIX });
  api.apply.mockResolvedValue({ data: MATRIX });
});

describe("Accesos matrix", () => {
  it("shows each cell's state", async () => {
    renderPage();
    expect(await screen.findByRole("button", { name: "Soporte → LAN Planta" })).toHaveTextContent("Permitido");
    expect(cell("Ventas", "LAN Planta")).toHaveTextContent("Sin regla");
  });

  it("cycles a cell and tracks only net pending changes", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Ventas → LAN Planta" });
    await userEvent.click(cell("Ventas", "LAN Planta")); // none -> allow
    expect(cell("Ventas", "LAN Planta")).toHaveTextContent("Permitido");
    expect(screen.getByText("1 cambio sin aplicar")).toBeInTheDocument();
    await userEvent.click(cell("Ventas", "LAN Planta")); // allow -> deny
    await userEvent.click(cell("Ventas", "LAN Planta")); // deny -> none (original)
    expect(screen.queryByText(/sin aplicar/)).toBeNull();
  });

  it("reviews the changes in plain language and applies only them", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Ventas → LAN Planta" });
    await userEvent.click(cell("Ventas", "LAN Planta"));
    await userEvent.click(screen.getByRole("button", { name: "Revisar y aplicar" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Ventas podrá entrar a LAN Planta (2 equipos)");
    await userEvent.click(within(dialog).getByRole("button", { name: "Aplicar cambios" }));
    expect(api.apply).toHaveBeenCalledWith([{ group_id: 2, network_id: 10, action: "allow" }]);
  });

  it("treats 'saved but not applied yet' as saved: clears the draft and reloads", async () => {
    const saved = { ...MATRIX, cells: [...MATRIX.cells, { group_id: 2, network_id: 10, action: "allow" as const }] };
    api.apply.mockRejectedValue({ isAxiosError: true, response: { status: 503, data: { saved: true, applied: false } } });
    renderPage();
    await screen.findByRole("button", { name: "Ventas → LAN Planta" });
    await userEvent.click(cell("Ventas", "LAN Planta"));
    api.matrix.mockResolvedValue({ data: saved });
    await userEvent.click(screen.getByRole("button", { name: "Revisar y aplicar" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Aplicar cambios" }));
    expect(await screen.findByText(/Se guardó, pero todavía no se aplicó/)).toBeInTheDocument();
    expect(screen.queryByText(/cambio sin aplicar/)).toBeNull();
    expect(cell("Ventas", "LAN Planta")).toHaveTextContent("Permitido");
  });

  it("discards the draft", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.click(cell("Soporte", "LAN Planta")); // allow -> deny
    await userEvent.click(screen.getByRole("button", { name: "Descartar" }));
    expect(cell("Soporte", "LAN Planta")).toHaveTextContent("Permitido");
  });

  it("warns when the firewall is off", async () => {
    api.matrix.mockResolvedValue({ data: { ...MATRIX, firewall_enabled: false } });
    renderPage();
    expect(await screen.findByText(/no se está aplicando/)).toBeInTheDocument();
  });
});

describe("Probar un acceso", () => {
  it("answers with the rule that decides", async () => {
    api.check.mockResolvedValue({ data: { allowed: true, reason: "allowed", network_id: 10, network_name: "LAN Planta", via: [{ kind: "group", name: "Soporte" }] } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "10.10.10.25");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    const result = await screen.findByRole("status");
    expect(result).toHaveTextContent("Permitido");
    expect(result).toHaveTextContent("Grupo Soporte");
    expect(api.check).toHaveBeenCalledWith(7, "10.10.10.25");
  });

  it("explains an IP outside every network", async () => {
    api.check.mockResolvedValue({ data: { allowed: false, reason: "no_network", network_id: null, network_name: null, via: [] } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "8.8.8.8");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByRole("status")).toHaveTextContent("no pertenece a ninguna red");
  });

  it("rejects an invalid IP without calling the API", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "10.10.300.1");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(screen.getByText("Escribí una IP o un dominio válido, por ejemplo 10.10.10.25 o intranet.empresa.com")).toBeInTheDocument();
    expect(api.check).not.toHaveBeenCalled();
  });

  it("tests a domain with the addresses the hub stored for it", async () => {
    api.check.mockResolvedValue({ data: { allowed: false, reason: "denied", network_id: null, network_name: null,
      via: [{ kind: "policy", name: null }], ports: [], domain: "intranet.empresa.com",
      resolved_ips: ["10.10.10.5", "172.16.5.9"], resolved_at: "2026-12-16T11:00:00+00:00", blocked_ip: "172.16.5.9" } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "intranet.empresa.com");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    const result = await screen.findByRole("status");
    expect(api.check).toHaveBeenCalledWith(7, "intranet.empresa.com");
    expect(result).toHaveTextContent("intranet.empresa.com resuelve a 10.10.10.5, 172.16.5.9");
    expect(result).toHaveTextContent("Bloqueado hacia 172.16.5.9");
  });

  it("explains that routes to a domain follow the rules with the firewall off", async () => {
    api.check.mockResolvedValue({ data: { allowed: false, reason: "domain_no_route", network_id: null, network_name: null,
      via: [], ports: [], domain: "intranet.empresa.com", resolved_ips: ["172.16.5.9"], resolved_at: null, blocked_ip: "172.16.5.9" } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "intranet.empresa.com");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByRole("status")).toHaveTextContent("las rutas hacia un dominio siguen las reglas");
  });

  it("explains a domain only a wildcard covers", async () => {
    api.check.mockResolvedValue({ data: { allowed: false, reason: "domain_wildcard", network_id: null, network_name: null,
      via: [], ports: [], domain: "erp.empresa.local", resolved_ips: [], resolved_at: null, blocked_ip: null } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "erp.empresa.local");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Lo cubre un comodín");
  });
});


describe("Firewall section header", () => {
  it("shows the three tabs and where rules are enforced", async () => {
    api.matrix.mockResolvedValue({ data: MATRIX });
    api.enforcement.mockResolvedValue({ data: { firewall_enabled: true, mesh_enabled: true, mesh_agents: 3, filtering_agents: 2 } });
    renderPage();
    const nav = await screen.findByRole("navigation", { name: "Secciones del firewall" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual(["Matriz", "Reglas", "Recursos"]);
    expect(await screen.findByText(/en 2 de 3 equipos con mesh/)).toBeInTheDocument();
  });

  it("warns when the firewall is off", async () => {
    api.matrix.mockResolvedValue({ data: MATRIX });
    api.enforcement.mockResolvedValue({ data: { firewall_enabled: false, mesh_enabled: false, mesh_agents: 0, filtering_agents: 0 } });
    renderPage();
    expect(await screen.findByText(/ninguna de estas reglas se aplica/)).toBeInTheDocument();
  });
});

describe("Postura requerida en la matriz", () => {
  it("sets the posture checks of an allowed cell", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    expect(screen.queryByRole("button", { name: "Postura requerida para Ventas → LAN Planta" })).toBeNull(); // no rule
    await userEvent.click(screen.getByRole("button", { name: "Postura requerida para Soporte → LAN Planta" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Firewall" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.apply).toHaveBeenCalledWith([{ group_id: 1, network_id: 10, action: "allow", posture_check_ids: [5] }]);
  });

  it("shows how many checks a cell requires", async () => {
    api.matrix.mockResolvedValue({ data: { ...MATRIX, cells: [{ group_id: 1, network_id: 10, action: "allow", posture_check_ids: [5, 6] }] } });
    renderPage();
    expect(await screen.findByRole("button", { name: "Postura requerida para Soporte → LAN Planta" })).toHaveTextContent("Pide 2 checks");
  });

  it("explains when a posture check kept an allow from applying", async () => {
    api.check.mockResolvedValue({ data: { allowed: false, reason: "posture", network_id: 10, network_name: "LAN Planta",
      via: [{ kind: "posture_check", name: "Firewall" }], ports: [] } });
    renderPage();
    await screen.findByRole("button", { name: "Soporte → LAN Planta" });
    await userEvent.selectOptions(await screen.findByLabelText("Desde"), "7");
    await userEvent.type(screen.getByLabelText("Hacia (IP o dominio)"), "10.10.10.25");
    await userEvent.click(screen.getByRole("button", { name: "Probar" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Check de postura «Firewall»");
    expect(status).toHaveTextContent("el equipo no cumple la postura");
  });

  it("saved but not applied yet: closes, refetches and warns", async () => {
    api.apply.mockRejectedValue({ response: { status: 503, data: { saved: true, applied: false } } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Postura requerida para Soporte → LAN Planta" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Firewall" }));
    const calls = api.matrix.mock.calls.length;
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(await screen.findByText(/Se guardó, pero todavía no se aplicó/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.matrix.mock.calls.length).toBeGreaterThan(calls);
  });
});
