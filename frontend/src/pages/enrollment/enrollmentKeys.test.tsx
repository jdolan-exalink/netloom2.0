import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EnrollmentKeysPage } from "./EnrollmentKeysPage";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn(), installInfo: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi: api }));
vi.mock("@/api/networks", () => ({ groupsApi: { list: () => Promise.resolve({ data: [{ id: 5, name: "servidores" }] }) } }));
const peers = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/peers", async (orig) => ({ ...(await orig<typeof import("@/api/peers")>()), peersApi: peers }));

const publicDownloadsApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/downloads", async (orig) => ({ ...(await orig<typeof import("@/api/downloads")>()), publicDownloadsApi }));

const INFO = { client_api_url: "https://vpn.example.com:7772", cert_sha256: "ab".repeat(32), spki_pin: "sha256//PIN=" };
const KEYS = [
  { id: 1, name: "Datacenter", key_prefix: "nlek_k2P", reusable: true, max_uses: null, uses: 3, group_ids: [5], tunnel_mode: "split",
    device_type: "server", expires_at: null, revoked_at: null, last_used_at: null, created_at: "2026-12-01T00:00:00Z", status: "active", overlay_name: null },
  { id: 2, name: "Laboratorio", key_prefix: "nlek_aa1", reusable: false, max_uses: 1, uses: 0, group_ids: [], tunnel_mode: "split",
    device_type: "server", expires_at: null, revoked_at: "2026-12-02T00:00:00Z", last_used_at: null, created_at: "2026-12-01T00:00:00Z", status: "revoked", overlay_name: "OT" },
];

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <EnrollmentKeysPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.installInfo.mockResolvedValue({ data: INFO });
  api.list.mockResolvedValue({ data: KEYS });
  peers.list.mockResolvedValue({ data: [] });
  publicDownloadsApi.list.mockResolvedValue({ data: { page_url: "https://vpn.example.com/descargas", items: [] } });
});

describe("Claves de alta page", () => {
  it("links the app downloads page when there is an app to offer", async () => {
    publicDownloadsApi.list.mockResolvedValue({ data: {
      page_url: "https://vpn.example.com/descargas", items: [{ platform: "linux", available: true }],
    } });
    renderPage();
    expect(await screen.findByText(/Bajá la app desde/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "https://vpn.example.com/descargas" })).toBeInTheDocument();
  });

  it("says nothing about downloads when there are none", async () => {
    renderPage();
    await screen.findByRole("table");
    expect(screen.queryByText(/Bajá la app desde/)).not.toBeInTheDocument();
  });

  it("lists every key in a table with uses, groups, network and state", async () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Claves de alta" })).toBeInTheDocument();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[1]).getByText("Datacenter")).toBeInTheDocument();
    expect(within(rows[1]).getByText("3 de ∞ usos")).toBeInTheDocument();
    expect(await within(rows[1]).findByText("servidores")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Red principal")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Revocada")).toBeInTheDocument();
    expect(within(rows[2]).getByText("OT")).toBeInTheDocument();
    expect(within(rows[2]).queryByRole("button", { name: "Revocar" })).toBeNull();
  });

  it("creates a key and shows it once with the install commands", async () => {
    api.create.mockResolvedValue({ data: { ...KEYS[0], id: 9, name: "web", key: "nlek_secret", uses: 0 } });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Nueva clave" }));
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "web");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ name: "web", reusable: false }));
    expect(await screen.findByLabelText("Clave de alta")).toHaveTextContent("nlek_secret");
    expect(screen.getByRole("tab", { name: "Linux" })).toHaveAttribute("aria-selected", "true");
  });

  it("asks before revoking", async () => {
    api.revoke.mockResolvedValue({});
    renderPage();
    const table = await screen.findByRole("table");
    await userEvent.click(within(table).getByRole("button", { name: "Revocar" }));
    const confirm = await screen.findByRole("dialog", { name: "¿Revocar la clave «Datacenter»?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Revocar" }));
    expect(api.revoke).toHaveBeenCalledWith(1);
  });
});
