import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Peer } from "@/types/peer";
import { DevicesPage } from "./DevicesPage";

const NOW = Date.now();
const ago = (s: number) => new Date(NOW - s * 1000).toISOString();

function peer(p: Partial<Peer>): Peer {
  return {
    id: 1, name: "x", description: null, peer_type: "roadwarrior", device_type: "laptop", os: "Windows",
    public_key: "k", assigned_ip: "100.169.0.10/32", network_id: null, tunnel_mode: "split", remote_subnets: [],
    dns: null, persistent_keepalive: 25, is_enabled: true, is_system: false, group_ids: [], created_at: "", updated_at: "",
    revoked_at: null, is_online: false, sync_status: "green", sync_message: "", config_revision: 1,
    applied_config_revision: 1, last_config_applied_at: null, last_config_downloaded_at: null,
    last_seen_at: null, last_handshake: 0, owner: null, ...p,
  };
}

const PEERS: Peer[] = [
  peer({ id: 1, name: "srv", is_system: true, peer_type: "server", assigned_ip: "100.169.0.1/32" }),
  peer({ id: 2, name: "lucia-laptop", owner: "lucia", assigned_ip: "100.169.0.14/32", group_ids: [10], is_online: true, last_handshake: NOW / 1000 - 30, last_seen_at: ago(20) }),
  peer({ id: 3, name: "pedro-movil", owner: "pedro", device_type: "android", os: "Android", assigned_ip: "100.169.0.15/32", sync_status: "yellow", is_online: true, last_handshake: NOW / 1000 - 40 }),
  peer({ id: 4, name: "sucursal-rosario", peer_type: "branch_office", device_type: "router", os: null, assigned_ip: "100.169.0.30/32", remote_subnets: ["192.168.70.0/24"] }),
];

const api = vi.hoisted(() => ({
  list: vi.fn(),
  createRoadWarrior: vi.fn(),
  createBranchOffice: vi.fn(),
  getPermissions: vi.fn(),
  getMetrics: vi.fn(),
  revoke: vi.fn(),
  regenerateKeys: vi.fn(),
  toggle: vi.fn(),
  approve: vi.fn(),
  reject: vi.fn(),
  setPostureExempt: vi.fn(),
  setSessionExpiryExempt: vi.fn(),
  requireLogin: vi.fn(),
  update: vi.fn(),
  updateGroups: vi.fn(),
  upsertOverride: vi.fn(),
  deleteOverride: vi.fn(),
}));

vi.mock("@/api/peers", () => ({
  peersApi: { ...api, configUrl: (id: number) => `/api/peers/${id}/config`, mikrotikConfigUrl: (id: number) => `/api/peers/${id}/config/mikrotik`, opnsenseConfigUrl: (id: number) => `/api/peers/${id}/config/opnsense`, qrcodeUrl: (id: number) => `/api/peers/${id}/qrcode` },
}));
vi.mock("@/api/networks", () => ({
  networksApi: { list: () => Promise.resolve({ data: [
    { id: 3, name: "Planta", subnet: "10.10.10.0/24", description: null, network_type: "lan",
      is_default: false, nat_enabled: true, peer_id: null, gateway_ip: null, peer_count: 0, peers: [] },
  ] }) },
  groupsApi: { list: () => Promise.resolve({ data: [
    { id: 1, name: "All", description: "Todos", member_count: 4 },
    { id: 10, name: "Soporte", description: null, member_count: 1 },
  ] }) },
}));
const users = vi.hoisted(() => ({ list: vi.fn(), resetPassword: vi.fn() }));
vi.mock("@/api/users", () => ({ usersApi: users }));
vi.mock("@/api/sync", () => ({
  syncApi: {
    overview: () =>
      Promise.resolve({
        data: {
          counts: { in_sync: 2, outdated: 1 },
          items: [
            { peer_id: 2, name: "lucia-laptop", channel: "app", state: "in_sync", router: null, missing_routes: [], extra_routes: [] },
            { peer_id: 3, name: "pedro-movil", channel: "manual", state: "outdated", router: null, missing_routes: ["10.2.0.0/16"], extra_routes: [] },
            { peer_id: 4, name: "sucursal-rosario", channel: "router_ssh", state: "in_sync", router: { vendor: "mikrotik", host: "192.168.10.1", port: 22 }, missing_routes: [], extra_routes: ["10.1.1.0/24"] },
          ],
        },
      }),
  },
}));
vi.mock("@/api/dashboard", () => ({
  dashboardApi: {
    peersStatus: () =>
      Promise.resolve({
        data: [
          { id: 2, name: "lucia-laptop", assigned_ip: "100.169.0.14/32", is_online: true, endpoint: "203.0.113.7:51820", last_handshake: NOW / 1000 - 30, rx_bytes: 1048576, tx_bytes: 2097152 },
          { id: 3, name: "pedro-movil", assigned_ip: "100.169.0.15/32", is_online: true, endpoint: null, last_handshake: 0, rx_bytes: 0, tx_bytes: 0 },
          { id: 4, name: "sucursal-rosario", assigned_ip: "100.169.0.30/32", is_online: false, endpoint: "198.51.100.4:51820", last_handshake: 0, rx_bytes: 0, tx_bytes: 0 },
        ],
      }),
  },
}));
const overlays = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/overlays", () => ({ overlaysApi: overlays }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { username: "admin", is_admin: true } }) }));

function renderPage(url = "/peers") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/peers" element={<DevicesPage />} />
          <Route path="/peers/:id" element={<DevicesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const rows = () => screen.getAllByRole("row").slice(1); // minus header

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: PEERS });
  overlays.list.mockResolvedValue({ data: { default: null, overlays: [], suggested_interface: "wg1", suggested_port: 51821 } });
  api.getPermissions.mockResolvedValue({
    data: { group_policies: [{ source_group_id: 1, dest_group_id: 2, action: "allow", direction: "both" }], overrides: [], final_cidrs: ["10.10.10.0/24"] },
  });
  api.revoke.mockResolvedValue({ data: { message: "ok" } });
  api.getMetrics.mockResolvedValue({ data: { range: "24h", tz: "UTC", bucket_seconds: 1800, sample_interval: 60, buckets: [],
    totals: { rx: 0, tx: 0, connected_ratio: null }, last_handshake: 0, last_connected_at: null } });
  api.regenerateKeys.mockResolvedValue({ data: PEERS[1] });
});

describe("Equipos list", () => {
  it("lists devices but not the server itself", async () => {
    renderPage();
    expect(await screen.findByText("lucia-laptop")).toBeInTheDocument();
    expect(rows()).toHaveLength(3);
    expect(screen.queryByText("srv")).toBeNull();
  });

  it("searches case-insensitively by name, owner or partial IP", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    const search = screen.getByRole("searchbox", { name: "Buscar equipos" });
    await userEvent.type(search, "LUCIA");
    expect(rows()).toHaveLength(1);
    await userEvent.clear(search);
    await userEvent.type(search, "100.169.0.1");
    expect(rows()).toHaveLength(2); // .14 and .15
  });

  it("filters devices with unapplied configuration", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    const chips = within(screen.getByRole("group", { name: "Filtrar equipos" }));
    const pill = chips.getByRole("button", { name: /Sin aplicar/ });
    expect(pill).toHaveTextContent("1");
    await userEvent.click(pill);
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("pedro-movil")).toBeInTheDocument();
  });

  it("shows an empty state when nothing matches", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar equipos" }), "zzz");
    expect(screen.getByText("No hay equipos que coincidan")).toBeInTheDocument();
  });

  it("shows the last connection and the relevant network data", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    // Conexión: handshake + última conexión + endpoint público
    expect(screen.getAllByText(/Última conexión/)).toHaveLength(3);
    expect(screen.getByText(/Desde 203\.0\.113\.7:51820/)).toBeInTheDocument();
    // Red: IP VPN + tráfico
    expect(screen.getByText("100.169.0.14")).toBeInTheDocument();
    expect(screen.getByText(/↓ 1 MB · ↑ 2 MB/)).toBeInTheDocument();
    // LAN del sitio sigue visible dentro de la columna Red
    expect(screen.getByText("192.168.70.0/24")).toBeInTheDocument();
    // El estado de configuración queda compacto junto al nombre
    expect(screen.getAllByText("Al día").length).toBeGreaterThan(0);
  });
});

describe("Alta de usuario remoto", () => {
  it("creates the device together with a local login account", async () => {
    api.createRoadWarrior.mockResolvedValue({
      data: peer({ id: 9, name: "juan-iphone", owner: "juan", assigned_ip: "100.169.0.20/32" }),
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar equipo" }));
    await userEvent.click(screen.getByRole("button", { name: /^Usuario remoto/ }));

    await userEvent.type(screen.getByLabelText("Nombre del equipo"), "Juan iPhone");
    await userEvent.type(screen.getByLabelText("Usuario de acceso"), "Juan");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.type(screen.getByLabelText("Confirmar contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));
    await userEvent.click(screen.getByRole("button", { name: /Crear usuario y equipo/ }));

    expect(api.createRoadWarrior).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Juan iPhone", username: "Juan", password: "secret123" }),
    );
  });

  it("stays on step 1 and explains what is missing when required data is blank", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar equipo" }));
    await userEvent.click(screen.getByRole("button", { name: /^Usuario remoto/ }));
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));

    expect(screen.getByText(/campos marcados en rojo/)).toBeInTheDocument();
    expect(screen.getByLabelText("Nombre del equipo")).toBeInTheDocument();
    expect(api.createRoadWarrior).not.toHaveBeenCalled();
  });

  it("marks the All group by default and lets it be unchecked", async () => {
    api.createRoadWarrior.mockResolvedValue({
      data: peer({ id: 9, name: "juan-iphone", owner: "juan", assigned_ip: "100.169.0.20/32" }),
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar equipo" }));
    await userEvent.click(screen.getByRole("button", { name: /^Usuario remoto/ }));

    await userEvent.type(screen.getByLabelText("Nombre del equipo"), "Juan iPhone");
    await userEvent.type(screen.getByLabelText("Usuario de acceso"), "juan");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.type(screen.getByLabelText("Confirmar contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));

    const all = screen.getByRole("checkbox", { name: "All" });
    expect(all).toBeChecked();

    await userEvent.click(all);
    expect(all).not.toBeChecked();

    await userEvent.click(screen.getByRole("button", { name: /Crear usuario y equipo/ }));
    expect(api.createRoadWarrior).toHaveBeenCalledWith(expect.objectContaining({ group_ids: [] }));
  });
});

describe("Alta en otra red VPN", () => {
  it("lets a new device join an extra overlay and shows its badge", async () => {
    overlays.list.mockResolvedValue({ data: {
      default: { name: "default", interface_name: "wg0", subnet: "100.169.0.0/16", address: "100.169.0.1/16", listen_port: 51820, endpoint: "vpn", peer_count: 3 },
      overlays: [{ id: 7, name: "Clientes", interface_name: "wg1", subnet: "10.60.0.0/24", enabled: true }],
      suggested_interface: "wg2", suggested_port: 51822,
    } });
    api.createRoadWarrior.mockResolvedValue({
      data: peer({ id: 9, name: "cli", owner: "cli", assigned_ip: "10.60.0.2/32", overlay_id: 7, overlay_name: "Clientes" }),
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar equipo" }));
    await userEvent.click(screen.getByRole("button", { name: /^Usuario remoto/ }));
    await userEvent.type(screen.getByLabelText("Nombre del equipo"), "cli");
    await userEvent.type(screen.getByLabelText("Usuario de acceso"), "cli");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.type(screen.getByLabelText("Confirmar contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));
    await userEvent.selectOptions(await screen.findByLabelText("Red VPN"), "7");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));
    await userEvent.click(screen.getByRole("button", { name: /Crear usuario y equipo/ }));
    expect(api.createRoadWarrior).toHaveBeenCalledWith(expect.objectContaining({ name: "cli", overlay_id: 7 }));
  });

  it("tags devices of an extra overlay in the table", async () => {
    api.list.mockResolvedValue({ data: [...PEERS, peer({ id: 8, name: "cli-pc", assigned_ip: "10.60.0.5/32", overlay_id: 7, overlay_name: "Clientes" })] });
    renderPage();
    expect(await screen.findByTitle("Red VPN: Clientes")).toHaveTextContent("Clientes");
  });
});

describe("Alta de sitio", () => {
  it("offers the MikroTik and OPNsense commands once the site is created", async () => {
    api.createBranchOffice.mockResolvedValue({
      data: peer({
        id: 9,
        name: "sucursal-norte",
        peer_type: "branch_office",
        device_type: "router",
        assigned_ip: "100.169.0.40/32",
        remote_subnets: ["192.168.50.0/24"],
      }),
    });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar equipo" }));
    await userEvent.click(screen.getByRole("button", { name: /^Sitio \(/ }));

    await userEvent.type(await screen.findByPlaceholderText("Sucursal Rosario"), "Sucursal Norte");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));

    await userEvent.type(screen.getByPlaceholderText("192.168.50.0/24"), "192.168.50.0/24");
    await userEvent.click(screen.getByRole("button", { name: /Siguiente/ }));

    await userEvent.click(screen.getByRole("button", { name: "Crear sitio" }));

    expect(await screen.findByRole("button", { name: /Copiar MikroTik/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Copiar OPNsense/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Configuración/ })).toBeInTheDocument();
    expect(api.createBranchOffice).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Sucursal Norte", remote_subnets: ["192.168.50.0/24"] }),
    );
  });
});

describe("Equipo detail", () => {
  it("opens the device detail in a popup instead of a side panel", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de lucia-laptop" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("region", { name: "Detalle de lucia-laptop" })).toBeInTheDocument();
  });

  it("separates the three states and says Nunca / No aplica", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de sucursal-rosario" }));
    const panel = screen.getByRole("region", { name: "Detalle de sucursal-rosario" });
    expect(within(panel).getByText("Conectado").parentElement).toHaveTextContent("No aplica");
    expect(within(panel).getByText("Túnel").parentElement).toHaveTextContent("Nunca");
  });

  it("explains what the device can reach and why", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de lucia-laptop" }));
    const panel = screen.getByRole("region", { name: "Detalle de lucia-laptop" });
    expect(await within(panel).findByText("10.10.10.0/24")).toBeInTheDocument();
    expect(within(panel).getByText(/Grupo Soporte/)).toBeInTheDocument();
  });

  it("asks for confirmation naming the device before deleting it", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de lucia-laptop" }));
    await userEvent.click(screen.getByRole("tab", { name: "Equipo" }));
    await userEvent.click(screen.getByRole("button", { name: "Eliminar" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("lucia-laptop");
    expect(api.revoke).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar equipo" }));
    expect(api.revoke).toHaveBeenCalledWith(2);
  });

  it("opens the editor from the device file", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de lucia-laptop" }));
    await userEvent.click(screen.getByRole("tab", { name: "Equipo" }));
    await userEvent.click(screen.getByRole("button", { name: "Editar" }));

    const dialog = await screen.findByRole("dialog", { name: "Editar lucia-laptop" });
    expect(within(dialog).getByLabelText("Nombre")).toHaveValue("lucia-laptop");
    expect(within(dialog).getByRole("checkbox", { name: "Soporte" })).toBeChecked();
  });

  it("asks for confirmation before regenerating keys", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de lucia-laptop" }));
    await userEvent.click(screen.getByRole("tab", { name: "Equipo" }));
    await userEvent.click(screen.getByRole("button", { name: "Regenerar claves" }));
    expect(api.regenerateKeys).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Regenerar claves" }));
    expect(api.regenerateKeys).toHaveBeenCalledWith(2);
  });

  it("surfaces the SSH router state for a site", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de sucursal-rosario" }));
    await userEvent.click(screen.getByRole("tab", { name: "Configuración" }));
    const panel = screen.getByRole("region", { name: "Detalle de sucursal-rosario" });
    expect(await within(panel).findByRole("heading", { name: "Router por SSH" })).toBeInTheDocument();
    expect(within(panel).getByText("MikroTik")).toBeInTheDocument();
    expect(within(panel).getByText("192.168.10.1:22")).toBeInTheDocument();
  });
});

describe("Resumen y acciones rápidas", () => {
  it("filters the list from the summary tiles", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    const stats = within(screen.getByRole("group", { name: "Resumen de equipos" }));
    expect(stats.getByRole("button", { name: "Equipos: 3" })).toBeInTheDocument();
    await userEvent.click(stats.getByRole("button", { name: "Sitios: 1" }));
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("sucursal-rosario")).toBeInTheDocument();
  });

  it("suspends a device from its row", async () => {
    api.toggle.mockResolvedValue({ data: PEERS[1] });
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("switch", { name: "Suspender lucia-laptop" }));
    // Cutting a tunnel asks first.
    expect(api.toggle).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog", { name: "¿Deshabilitar lucia-laptop?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Deshabilitar" }));
    expect(api.toggle).toHaveBeenCalledWith(2);
  });

  it("a device that keeps its own key has nothing to download or regenerate", async () => {
    api.list.mockResolvedValue({ data: PEERS.map((p) => (p.id === 2 ? { ...p, key_source: "client" } : p)) });
    renderPage();
    await screen.findByText("lucia-laptop");
    expect(screen.queryByRole("button", { name: "Descargar configuración lucia-laptop" })).not.toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Generada en el equipo: lucia-laptop" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Descargar configuración pedro-movil" })).toBeInTheDocument();
  });

  it("disables several devices at once after confirming, skipping those already off", async () => {
    api.toggle.mockResolvedValue({ data: {} });
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("checkbox", { name: "Seleccionar todos los de esta página" }));
    const bar = screen.getByRole("region", { name: "Acciones sobre la selección" });
    expect(within(bar).getByText(/seleccionados/)).toBeInTheDocument();
    await userEvent.click(within(bar).getByRole("button", { name: "Deshabilitar" }));
    expect(api.toggle).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog", { name: /¿Deshabilitar \d+ equipos\?/ });
    await userEvent.click(within(dialog).getByRole("button", { name: "Deshabilitar" }));
    const enabled = PEERS.filter((p) => !p.is_system && p.is_enabled).map((p) => p.id);
    await vi.waitFor(() => expect(api.toggle).toHaveBeenCalledTimes(enabled.length));
    expect(api.toggle.mock.calls.map((c) => c[0]).sort()).toEqual(enabled.sort());
  });

  it("opens the device from its own URL", async () => {
    renderPage("/peers/2");
    expect(await screen.findByRole("dialog", { name: "lucia-laptop" })).toBeInTheDocument();
  });

  it("pages long lists 50 at a time", async () => {
    const many = Array.from({ length: 120 }, (_, i) => ({ ...PEERS[1], id: 1000 + i, name: `equipo-${i}`, assigned_ip: `100.169.1.${i}/32` }));
    api.list.mockResolvedValue({ data: many });
    renderPage();
    await screen.findByText("equipo-0");
    const pager = screen.getByRole("navigation", { name: "Páginas de equipos" });
    expect(within(pager).getByText("1–50 de 120")).toBeInTheDocument();
    await userEvent.click(within(pager).getByRole("button", { name: "Siguiente" }));
    expect(await screen.findByText("equipo-50")).toBeInTheDocument();
    expect(screen.queryByText("equipo-0")).not.toBeInTheDocument();
  });

  it("shows placeholders while loading, never the empty message", async () => {
    api.list.mockReturnValue(new Promise(() => {}));
    renderPage();
    expect(await screen.findByRole("status")).toHaveTextContent("Cargando…");
    expect(screen.queryByText(/no hay equipos/i)).not.toBeInTheDocument();
  });

  it("shows the error and lets you retry", async () => {
    api.list.mockRejectedValue(new Error("Servidor caído"));
    renderPage();
    expect(await screen.findByText("No se pudo cargar la información")).toBeInTheDocument();
    expect(screen.getByText(/Servidor caído/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });

  it("detects the connection type and the route differences", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    expect(screen.getByText("NetLoom")).toBeInTheDocument();
    expect(screen.getByText("Cliente WireGuard")).toBeInTheDocument();
    expect(screen.getByText("Router MikroTik")).toBeInTheDocument();
    expect(screen.getByText("Sin diferencias")).toBeInTheDocument();
    expect(screen.getByText("Falta 1 ruta")).toBeInTheDocument();
    expect(screen.getByText("Sobra 1 ruta")).toBeInTheDocument();
  });

  it("opens one popup with every way to install the configuration", async () => {
    renderPage();
    await screen.findByText("sucursal-rosario");
    await userEvent.click(screen.getByRole("button", { name: "Descargar configuración sucursal-rosario" }));

    const dialog = await screen.findByRole("dialog", { name: "Configuración de sucursal-rosario" });
    expect(within(dialog).getByRole("button", { name: "Descargar .conf" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Copiar comando MikroTik" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Copiar comando OPNsense" })).toBeInTheDocument();
    // Every option says how to use it, without a legend elsewhere.
    expect(within(dialog).getByText(/New Terminal/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Command Prompt/)).toBeInTheDocument();
    // A site installs as a router: the command also carries the LAN masquerade.
    expect(within(dialog).getByText("OPNsense · router (sitio)")).toBeInTheDocument();
    expect(within(dialog).getByText(/natea la LAN del sitio hacia el túnel/)).toBeInTheDocument();
    // A router is configured by hand: there is nothing to scan.
    expect(within(dialog).queryByRole("img")).toBeNull();
    expect(within(dialog).getByText(/no usan QR/)).toBeInTheDocument();
  });

  it("labels the OPNsense command with the mode of the device", async () => {
    const originalCreateObjectURL = URL.createObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:qr");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, blob: () => Promise.resolve(new Blob(["qr"])) }));

    try {
      renderPage();
      await screen.findByText("lucia-laptop");
      await userEvent.click(screen.getByRole("button", { name: "Descargar configuración lucia-laptop" }));

      const dialog = await screen.findByRole("dialog", { name: "Configuración de lucia-laptop" });
      expect(within(dialog).getByRole("button", { name: "Descargar .conf" })).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Copiar comando MikroTik" })).toBeInTheDocument();
      // A client installs a roadwarrior tunnel, not a site with NAT.
      expect(within(dialog).getByRole("button", { name: "Copiar comando OPNsense" })).toBeInTheDocument();
      expect(within(dialog).getByText("OPNsense · roadwarrior")).toBeInTheDocument();
      expect(within(dialog).getByText(/instala el túnel de este equipo hacia NetLoom/)).toBeInTheDocument();
      expect(within(dialog).queryByText(/natea la LAN/)).toBeNull();
    } finally {
      if (originalCreateObjectURL) URL.createObjectURL = originalCreateObjectURL;
      else delete (URL as unknown as Record<string, unknown>).createObjectURL;
      vi.unstubAllGlobals();
    }
  });

  it("shows the reason the server gave when a copy fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        text: () => Promise.resolve('{"detail":"El script de OPNsense es para sitios (routers), no para clientes"}'),
      }),
    );

    try {
      renderPage();
      await screen.findByText("sucursal-rosario");
      await userEvent.click(screen.getByRole("button", { name: "Descargar configuración sucursal-rosario" }));
      await userEvent.click(await screen.findByRole("button", { name: "Copiar comando OPNsense" }));

      expect(await screen.findByRole("alert")).toHaveTextContent("El script de OPNsense es para sitios");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("copies the command to the clipboard instead of saving a file", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: () => Promise.resolve('/ip route add dst-address=10.2.0.0/16 gateway="netloom"'),
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      renderPage();
      await screen.findByText("sucursal-rosario");
      await userEvent.click(screen.getByRole("button", { name: "Descargar configuración sucursal-rosario" }));
      await userEvent.click(await screen.findByRole("button", { name: "Copiar comando MikroTik" }));

      expect(await screen.findByText("Copiado")).toBeInTheDocument();
      expect(writeText).toHaveBeenCalledWith('/ip route add dst-address=10.2.0.0/16 gateway="netloom"');
      expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/config/mikrotik"), expect.anything());
      // Nothing is downloaded: no anchor is ever created.
      expect(document.querySelector("a[download]")).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("shows the QR of a device with the instructions to scan it", async () => {
    const originalCreateObjectURL = URL.createObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:qr");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, blob: () => Promise.resolve(new Blob(["qr"])) }));

    try {
      renderPage();
      await screen.findByText("lucia-laptop");
      await userEvent.click(screen.getByRole("button", { name: "Descargar configuración lucia-laptop" }));

      const dialog = await screen.findByRole("dialog", { name: "Configuración de lucia-laptop" });
      expect(await within(dialog).findByRole("img", { name: /código QR de la configuración de lucia-laptop/i })).toBeInTheDocument();
      expect(within(dialog).getByText(/Escanear código QR/)).toBeInTheDocument();
    } finally {
      if (originalCreateObjectURL) URL.createObjectURL = originalCreateObjectURL;
      else delete (URL as unknown as Record<string, unknown>).createObjectURL;
      vi.unstubAllGlobals();
    }
  });

  it("opens the editor from its row", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Editar lucia-laptop" }));
    expect(await screen.findByLabelText("Nombre")).toBeInTheDocument();
  });

  it("keeps the less used row actions in a menu", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Editar lucia-laptop" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Estado y transferencia lucia-laptop" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Restablecer contraseña lucia-laptop" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Regenerar claves lucia-laptop" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Eliminar lucia-laptop" })).toBeInTheDocument();
  });

  it("hides the password reset when the device has no local account", async () => {
    renderPage();
    await screen.findByText("sucursal-rosario");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones sucursal-rosario" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).queryByRole("menuitem", { name: /Restablecer contraseña/ })).toBeNull();
    expect(within(menu).getByRole("menuitem", { name: "Eliminar sucursal-rosario" })).toBeInTheDocument();
  });

  it("shows connection and traffic in its own popup", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Estado y transferencia lucia-laptop" }));

    const dialog = await screen.findByRole("dialog", { name: "Estado de lucia-laptop" });
    expect(within(dialog).getByText("1 MB")).toBeInTheDocument();
    expect(within(dialog).getByText("2 MB")).toBeInTheDocument();
    expect(within(dialog).getByText("203.0.113.7:51820")).toBeInTheDocument();
    expect(within(dialog).getByText(/Total transferido: 3 MB/)).toBeInTheDocument();
  });

  it("resets the password of the account behind a device", async () => {
    users.list.mockResolvedValue({
      data: [{
        id: 7, username: "lucia", email: null, is_active: true, is_admin: false,
        must_change_password: false, auth_source: "local",
        last_login_at: null, last_failed_login_at: null, failed_login_count: 0,
        created_at: "", updated_at: "",
      }],
    });
    users.resetPassword.mockResolvedValue({ data: {} });

    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Restablecer contraseña lucia-laptop" }));

    const dialog = await screen.findByRole("dialog", { name: "Restablecer contraseña de lucia" });
    await userEvent.type(within(dialog).getByLabelText("Nueva contraseña"), "secret123");
    await userEvent.type(within(dialog).getByLabelText("Repetir contraseña"), "secret123");
    await userEvent.click(within(dialog).getByRole("button", { name: "Restablecer" }));

    expect(users.resetPassword).toHaveBeenCalledWith(7, "secret123");
    expect(await within(dialog).findByText("Contraseña restablecida")).toBeInTheDocument();
  });

  it("edits groups and access exceptions from one screen", async () => {
    api.update.mockResolvedValue({ data: PEERS[1] });
    api.updateGroups.mockResolvedValue({ data: PEERS[1] });
    api.upsertOverride.mockResolvedValue({ data: {} });

    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Editar lucia-laptop" }));

    const dialog = await screen.findByRole("dialog", { name: "Editar lucia-laptop" });
    expect(within(dialog).getByLabelText("Nombre")).toHaveValue("lucia-laptop");
    expect(within(dialog).getByText("Accesos")).toBeInTheDocument();

    // Drop the group it belongs to and add an exception for one network.
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "Soporte" }));
    await userEvent.selectOptions(within(dialog).getByLabelText("Elegir una red"), "3");
    await userEvent.click(within(dialog).getByRole("button", { name: "Agregar acceso" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));

    expect(api.update).toHaveBeenCalledWith(2, expect.objectContaining({ name: "lucia-laptop", network_id: null }));
    expect(api.updateGroups).toHaveBeenCalledWith(2, []);
    expect(api.upsertOverride).toHaveBeenCalledWith(2, 3, "allow", undefined);
    expect(await screen.findByText("lucia-laptop")).toBeInTheDocument();
  });
});

describe("deep link from the map", () => {
  it("opens the device given in ?id=", async () => {
    renderPage("/peers?id=3");
    expect(await screen.findByRole("region", { name: "Detalle de pedro-movil" })).toBeInTheDocument();
  });
});

describe("Aprobación de equipos", () => {
  const WAITING: Peer[] = [
    ...PEERS,
    peer({ id: 7, name: "ana@local", owner: "ana", assigned_ip: "100.169.0.17/32", is_enabled: false, approval_status: "pending" }),
    peer({ id: 8, name: "beto@local", owner: "beto", assigned_ip: "100.169.0.18/32", pending_public_key: "NEWKEY0123456789abcdefghijklmnopqrstuvwxyz=" }),
  ];

  beforeEach(() => {
    api.list.mockResolvedValue({ data: WAITING });
    api.approve.mockResolvedValue({ data: WAITING[4] });
    api.reject.mockResolvedValue({ data: WAITING[5] });
  });

  it("filters the devices waiting for approval and marks them", async () => {
    renderPage();
    await screen.findByText("ana@local");
    const chips = within(screen.getByRole("group", { name: "Filtrar equipos" }));
    const pill = chips.getByRole("button", { name: /Por aprobar/ });
    expect(pill).toHaveTextContent("2");
    await userEvent.click(pill);
    expect(rows()).toHaveLength(2);
    expect(screen.getAllByText("Espera aprobación")).toHaveLength(2);
  });

  it("approves from the row menu", async () => {
    renderPage();
    await screen.findByText("ana@local");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones ana@local" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Aprobar ana@local" }));
    expect(api.approve).toHaveBeenCalledWith(7);
  });

  it("asks before rejecting", async () => {
    renderPage();
    await screen.findByText("beto@local");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones beto@local" }));
    await userEvent.click(screen.getByRole("menuitem", { name: "Rechazar beto@local" }));
    const dialog = await screen.findByRole("dialog");
    expect(api.reject).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Rechazar pedido" }));
    expect(api.reject).toHaveBeenCalledWith(8);
  });

  it("does not offer approval for approved devices", async () => {
    renderPage();
    await screen.findByText("lucia-laptop");
    await userEvent.click(screen.getByRole("button", { name: "Más acciones lucia-laptop" }));
    expect(screen.queryByRole("menuitem", { name: /Aprobar/ })).toBeNull();
  });
});

describe("Postura del dispositivo", () => {
  const FAILS = [{ check: "disk_encrypted", message: "El disco no está cifrado" }];
  const POSTURE: Peer[] = [
    ...PEERS,
    peer({ id: 9, name: "caro@local", owner: "caro", assigned_ip: "100.169.0.19/32", posture_status: "failing",
           posture_failures: FAILS, posture_quarantined: true }),
    peer({ id: 10, name: "dani@local", owner: "dani", assigned_ip: "100.169.0.20/32", posture_status: "failing",
           posture_failures: FAILS }),
    peer({ id: 11, name: "eli@local", owner: "eli", assigned_ip: "100.169.0.21/32", posture_status: "failing",
           posture_failures: FAILS, posture_exempt: true }),
  ];

  beforeEach(() => {
    api.list.mockResolvedValue({ data: POSTURE });
    api.setPostureExempt.mockResolvedValue({ data: { ...POSTURE[POSTURE.length - 3], posture_exempt: true, posture_quarantined: false } });
  });

  it("filters the devices that fail and marks quarantine", async () => {
    renderPage();
    await screen.findByText("caro@local");
    const chips = within(screen.getByRole("group", { name: "Filtrar equipos" }));
    const pill = chips.getByRole("button", { name: /No cumple/ });
    expect(pill).toHaveTextContent("2"); // an exempt device does not count
    await userEvent.click(pill);
    expect(rows()).toHaveLength(2);
    expect(screen.getByText("En cuarentena")).toBeInTheDocument();
    expect(screen.getAllByText("No cumple", { selector: "span" }).length).toBeGreaterThanOrEqual(1);
  });

  it("shows what fails in the detail and exempts the device", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de caro@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de caro@local" }));
    expect(panel.getByText("El disco no está cifrado")).toBeInTheDocument();
    expect(panel.getByText(/informa sobre sí mismo/)).toBeInTheDocument();
    await userEvent.click(panel.getByRole("switch", { name: "Eximir de los requisitos de seguridad" }));
    expect(api.setPostureExempt).toHaveBeenCalledWith(9, true);
  });

  it("shows what each per-rule posture check made of the device", async () => {
    const checked = peer({ id: 13, name: "gabi@local", owner: "gabi", assigned_ip: "100.169.0.23/32", posture_status: "ok",
      posture_checks: [
        { id: 1, name: "Producción", status: "failing", failures: [{ check: "firewall", message: "El firewall del sistema está apagado" }] },
        { id: 2, name: "Wiki", status: "ok", failures: [] },
      ] });
    api.list.mockResolvedValue({ data: [...POSTURE, checked] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de gabi@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de gabi@local" }));
    expect(panel.getByText("Checks de postura")).toBeInTheDocument();
    const items = panel.getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toContain("Producción · No cumple: El firewall del sistema está apagado");
    expect(items).toContain("Wiki · Cumple");
  });

  it("lets an admin exempt a quarantined device that never reported", async () => {
    const silent = peer({ id: 12, name: "fede@local", owner: "fede", assigned_ip: "100.169.0.22/32",
                          posture_status: null, posture_quarantined: true });
    api.list.mockResolvedValue({ data: [...POSTURE, silent] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de fede@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de fede@local" }));
    await userEvent.click(panel.getByRole("switch", { name: "Eximir de los requisitos de seguridad" }));
    expect(api.setPostureExempt).toHaveBeenCalledWith(12, true);
  });
});

describe("Vencimiento de sesión del dispositivo", () => {
  const inDays = (d: number) => new Date(NOW + d * 86400000).toISOString();
  const SESSIONS: Peer[] = [
    ...PEERS,
    peer({ id: 20, name: "gabi@local", owner: "gabi", assigned_ip: "100.169.0.40/32", session_expiry_applies: true,
           session_expires_at: inDays(5.5), session_started_at: ago(86400 * 2) }),
    peer({ id: 21, name: "hugo@local", owner: "hugo", assigned_ip: "100.169.0.41/32", session_expiry_applies: true,
           session_expired: true, session_expires_at: null }),
    peer({ id: 22, name: "ines@local", owner: "ines", assigned_ip: "100.169.0.42/32", session_expiry_exempt: true }),
  ];

  beforeEach(() => {
    api.list.mockResolvedValue({ data: SESSIONS });
    api.requireLogin.mockResolvedValue({ data: { ...SESSIONS[SESSIONS.length - 3], session_expired: true } });
    api.setSessionExpiryExempt.mockResolvedValue({ data: { ...SESSIONS[SESSIONS.length - 3], session_expiry_exempt: true } });
  });

  it("filters and marks the devices whose session expired", async () => {
    renderPage();
    await screen.findByText("hugo@local");
    const chips = within(screen.getByRole("group", { name: "Filtrar equipos" }));
    const pill = chips.getByRole("button", { name: /Sesión vencida/ });
    expect(pill).toHaveTextContent("1");
    await userEvent.click(pill);
    expect(rows()).toHaveLength(1);
    expect(within(rows()[0]).getByText("Sesión vencida")).toBeInTheDocument();
  });

  it("shows when the session ends and asks for a new sign-in", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de gabi@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de gabi@local" }));
    expect(panel.getByText(/vence en 6 días/)).toBeInTheDocument();
    await userEvent.click(panel.getByRole("button", { name: "Pedir nuevo inicio de sesión" }));
    expect(api.requireLogin).not.toHaveBeenCalled(); // it asks first
    await userEvent.click(panel.getByRole("button", { name: "Sí, vencer la sesión ahora" }));
    expect(api.requireLogin).toHaveBeenCalledWith(20);
    await userEvent.click(panel.getByRole("switch", { name: "No vencer la sesión de este equipo" }));
    expect(api.setSessionExpiryExempt).toHaveBeenCalledWith(20, true);
  });

  it("explains an expired session", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de hugo@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de hugo@local" }));
    expect(panel.getByText(/Vencida: no tiene acceso/)).toBeInTheDocument();
    expect(panel.queryByRole("button", { name: "Pedir nuevo inicio de sesión" })).toBeNull();
  });

  it("shows an exempt device", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de ines@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de ines@local" }));
    expect(panel.getByRole("switch", { name: "No vencer la sesión de este equipo" })).toBeChecked();
    expect(panel.queryByRole("button", { name: "Pedir nuevo inicio de sesión" })).toBeNull();
  });
});

describe("Vencimiento de sesión: casos límite", () => {
  it("shows a session past its end as expired while the hub catches up", async () => {
    api.list.mockResolvedValue({ data: [...PEERS, peer({ id: 30, name: "juan@local", owner: "juan", assigned_ip: "100.169.0.60/32",
      session_expiry_applies: true, session_expires_at: ago(120) })] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de juan@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de juan@local" }));
    expect(panel.getByText(/Sesión vencida/)).toBeInTheDocument();
    expect(panel.queryByText(/vence hoy/)).toBeNull();
  });

  it("shows when asking for a new sign-in fails", async () => {
    api.list.mockResolvedValue({ data: [...PEERS, peer({ id: 31, name: "kari@local", owner: "kari", assigned_ip: "100.169.0.61/32",
      session_expiry_applies: true, session_expires_at: new Date(NOW + 9 * 86400000).toISOString() })] });
    api.requireLogin.mockRejectedValue(new Error("boom"));
    api.setSessionExpiryExempt.mockRejectedValue(new Error("boom"));
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Ver ficha de kari@local" }));
    const panel = within(screen.getByRole("region", { name: "Detalle de kari@local" }));
    await userEvent.click(panel.getByRole("switch", { name: "No vencer la sesión de este equipo" }));
    expect(await panel.findByRole("alert")).toHaveTextContent("No se pudo cambiar la sesión del equipo");
    await userEvent.click(panel.getByRole("button", { name: "Pedir nuevo inicio de sesión" }));
    await userEvent.click(panel.getByRole("button", { name: "Sí, vencer la sesión ahora" }));
    expect(api.requireLogin).toHaveBeenCalledWith(31);
    expect(await panel.findByRole("alert")).toHaveTextContent("No se pudo cambiar la sesión del equipo");
  });
});
