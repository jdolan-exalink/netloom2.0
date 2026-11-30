import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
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
  peer({ id: 4, name: "sucursal-rosario", peer_type: "branch_office", device_type: "router", os: null, assigned_ip: "100.169.0.30/32" }),
];

const api = vi.hoisted(() => ({
  list: vi.fn(),
  getPermissions: vi.fn(),
  revoke: vi.fn(),
  regenerateKeys: vi.fn(),
  toggle: vi.fn(),
  updateGroups: vi.fn(),
}));

vi.mock("@/api/peers", () => ({
  peersApi: { ...api, configUrl: (id: number) => `/api/peers/${id}/config`, mikrotikConfigUrl: (id: number) => `/api/peers/${id}/config/mikrotik`, qrcodeUrl: (id: number) => `/api/peers/${id}/qrcode` },
}));
vi.mock("@/api/networks", () => ({
  networksApi: { list: () => Promise.resolve({ data: [] }) },
  groupsApi: { list: () => Promise.resolve({ data: [{ id: 10, name: "Soporte", description: null, member_count: 1 }] }) },
}));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { username: "admin", is_admin: true } }) }));

function renderPage(url = "/peers") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <DevicesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const rows = () => screen.getAllByRole("row").slice(1); // minus header

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: PEERS });
  api.getPermissions.mockResolvedValue({
    data: { group_policies: [{ zone_id: 5, zone_name: "Planta", action: "allow", source: "group", group_id: 10 }], overrides: [], final_cidrs: ["10.10.10.0/24"] },
  });
  api.revoke.mockResolvedValue({ data: { message: "ok" } });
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
    const pill = screen.getByRole("button", { name: /Sin aplicar/ });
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
});

describe("Equipo detail", () => {
  it("separates the three states and says Nunca / No aplica", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /sucursal-rosario/ }));
    const panel = screen.getByRole("region", { name: "Detalle de sucursal-rosario" });
    expect(within(panel).getByText("Conectado").parentElement).toHaveTextContent("No aplica");
    expect(within(panel).getByText("Túnel").parentElement).toHaveTextContent("Nunca");
  });

  it("explains what the device can reach and why", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /lucia-laptop/ }));
    const panel = screen.getByRole("region", { name: "Detalle de lucia-laptop" });
    expect(await within(panel).findByText("10.10.10.0/24")).toBeInTheDocument();
    expect(within(panel).getByText(/Grupo Soporte/)).toBeInTheDocument();
  });

  it("asks for confirmation naming the device before deleting it", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /lucia-laptop/ }));
    await userEvent.click(screen.getByRole("button", { name: "Eliminar" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("lucia-laptop");
    expect(api.revoke).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar equipo" }));
    expect(api.revoke).toHaveBeenCalledWith(2);
  });

  it("asks for confirmation before regenerating keys", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /lucia-laptop/ }));
    await userEvent.click(screen.getByRole("button", { name: "Regenerar claves" }));
    expect(api.regenerateKeys).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Regenerar claves" }));
    expect(api.regenerateKeys).toHaveBeenCalledWith(2);
  });
});

describe("deep link from the map", () => {
  it("opens the device given in ?id=", async () => {
    renderPage("/peers?id=3");
    expect(await screen.findByRole("region", { name: "Detalle de pedro-movil" })).toBeInTheDocument();
  });
});
