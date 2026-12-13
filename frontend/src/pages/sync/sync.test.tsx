import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RouterTarget, SyncItem } from "@/api/sync";
import { SyncPage } from "./SyncPage";

const router: RouterTarget = {
  id: 5, peer_id: 4, peer_name: "sucursal-rosario", vendor: "mikrotik", host: "192.168.10.1", port: 22,
  username: "admin", auth_method: "password", has_secret: true, interface_name: "netloom",
  host_key_fingerprint: "SHA256:abc", auto_sync: false, applied_revision: 3, config_revision: 4, outdated: true,
  last_status: "drift", last_message: "Faltan rutas: 10.2.0.0/16", last_checked_at: null, last_synced_at: null,
};
const item = (p: Partial<SyncItem>): SyncItem => ({
  peer_id: 1, name: "x", peer_type: "roadwarrior", device_type: "laptop", user: null, channel: "app", state: "in_sync",
  message: "", config_revision: 4, applied_revision: 4, last_applied_at: null, last_seen_at: null, online: false, router: null,
  missing_routes: [], extra_routes: [], ...p,
});
const ITEMS: SyncItem[] = [
  item({ peer_id: 1, name: "lucia-laptop", user: "lucia" }),
  item({ peer_id: 2, name: "pedro-movil", channel: "manual", state: "outdated", message: "Configuración manual: volvé a descargar el archivo o el QR", applied_revision: 3 }),
  item({ peer_id: 3, name: "planta", peer_type: "branch_office", channel: "manual", state: "never" }),
  item({ peer_id: 4, name: "sucursal-rosario", peer_type: "branch_office", channel: "router_ssh", state: "outdated", message: "Faltan rutas: 10.2.0.0/16", applied_revision: 3, router }),
];

const api = vi.hoisted(() => ({
  overview: vi.fn(),
  preview: vi.fn(),
  sync: vi.fn(),
  deploy: vi.fn(),
  check: vi.fn(),
  test: vi.fn(),
  syncOutdatedRouters: vi.fn(),
  createRouter: vi.fn(),
  updateRouter: vi.fn(),
  deleteRouter: vi.fn(),
  forgetHostKey: vi.fn(),
}));
vi.mock("@/api/sync", () => ({ syncApi: api }));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><SyncPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("SyncPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.overview.mockResolvedValue({ data: { items: ITEMS, counts: { in_sync: 1, outdated: 2, never: 1 } } });
  });

  it("shows only pending items by default and how each one gets updated", async () => {
    renderPage();
    expect(await screen.findByText("pedro-movil")).toBeInTheDocument();
    expect(screen.queryByText("lucia-laptop")).not.toBeInTheDocument();
    expect(screen.getByText(/MikroTik · 192.168.10.1/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Gestionar por SSH/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Volver a descargar" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Todos" }));
    expect(screen.getByText("lucia-laptop")).toBeInTheDocument();
  });

  it("previews the router commands before applying them", async () => {
    api.preview.mockResolvedValue({ data: { ok: true, commands: ['/ip route add dst-address=10.2.0.0/16 gateway="netloom" comment="netloom-4"'], warnings: [] } });
    api.sync.mockResolvedValue({ data: { ok: true, status: "in_sync", message: "Aplicado (1 cambios)", commands: ["x"] } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Sincronizar" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/10.2.0.0\/16/)).toBeInTheDocument();
    expect(api.sync).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Aplicar en el router" }));
    expect(api.sync).toHaveBeenCalledWith(5);
    expect(await screen.findByText(/Aplicado \(1 cambios\)/)).toBeInTheDocument();
  });

  it("copies the command list so it can be pasted by hand", async () => {
    const commands = ['/ip route add dst-address=10.2.0.0/16 gateway="netloom" comment="netloom-4"'];
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    api.preview.mockResolvedValue({ data: { ok: true, commands, warnings: [] } });

    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Sincronizar" }));
    const dialog = await screen.findByRole("dialog");

    await userEvent.click(within(dialog).getByRole("button", { name: "Copiar comandos" }));
    expect(writeText).toHaveBeenCalledWith(commands.join("\n"));
    expect(await within(dialog).findByRole("button", { name: "Comandos copiados" })).toBeInTheDocument();
  });

  it("creates the SSH target for a site from the dialog", async () => {
    api.createRouter.mockResolvedValue({ data: { ...router, id: 9, peer_id: 3 } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: /Gestionar por SSH/ }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Dirección SSH"), "10.0.0.1");
    await userEvent.type(within(dialog).getByLabelText("Usuario"), "admin");
    await userEvent.type(within(dialog).getByLabelText("Contraseña"), "pw");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.createRouter).toHaveBeenCalledWith(expect.objectContaining({ peer_id: 3, host: "10.0.0.1", username: "admin", secret: "pw", vendor: "mikrotik" }));
  });
});
