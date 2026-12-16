import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { UserDetail } from "@/api/users";
import { UsersPage } from "./UsersPage";

const NOW = Date.now();
const ago = (s: number) => new Date(NOW - s * 1000).toISOString();

function person(p: Partial<UserDetail>): UserDetail {
  return {
    id: 1,
    username: "x",
    email: null,
    is_active: true,
    is_admin: false,
    must_change_password: false,
    auth_source: "local",
    last_login_at: null,
    last_failed_login_at: null,
    failed_login_count: 0,
    created_at: ago(86_400),
    updated_at: ago(86_400),
    groups: [],
    ...p,
  };
}

const PEOPLE: UserDetail[] = [
  person({ id: 1, username: "admin", is_admin: true, role: "admin", last_login_at: ago(3600) }),
  person({ id: 2, username: "juan", email: "juan@exalink.com", must_change_password: true, groups: [{ id: 1, name: "All", description: null }] }),
  person({ id: 3, username: "amalia", is_active: false }),
  person({ id: 4, username: "olga", email: "olga@ejemplo.org", is_admin: true, role: "operator", totp_enabled: true }),
];

const usersApi = vi.hoisted(() => ({
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  disable: vi.fn(),
  enable: vi.fn(),
  resetPassword: vi.fn(),
  getGroups: vi.fn(),
  assignGroups: vi.fn(),
  removeGroup: vi.fn(),
  getNetworks: vi.fn(),
  assignNetwork: vi.fn(),
  removeNetwork: vi.fn(),
}));
const groupsApi = vi.hoisted(() => ({ list: vi.fn() }));
const authApi = vi.hoisted(() => ({ mfaReset: vi.fn() }));
const me = vi.hoisted(() => ({ role: "admin" }));

vi.mock("@/api/auth", () => ({ authApi }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, username: "admin", is_admin: true, role: me.role } }),
}));

vi.mock("@/api/users", () => ({ usersApi, groupsApi }));
vi.mock("@/api/invitations", () => ({
  invitationsApi: { list: () => Promise.resolve({ data: [] }), create: vi.fn(), resend: vi.fn(), revoke: vi.fn() },
}));
vi.mock("@/api/networks", () => ({
  networksApi: { list: () => Promise.resolve({ data: [{ id: 7, name: "LAN Server", subnet: "10.22.26.0/24", network_type: "lan" }] }) },
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <UsersPage />
    </QueryClientProvider>,
  );
}

const rows = () => screen.getAllByRole("row").slice(1); // minus header

beforeEach(() => {
  Object.values(usersApi).forEach((f) => f.mockReset());
  me.role = "admin";
  authApi.mfaReset.mockReset().mockResolvedValue({ data: { detail: "ok" } });
  usersApi.update.mockResolvedValue({ data: {} });
  usersApi.list.mockResolvedValue({ data: PEOPLE });
  usersApi.getNetworks.mockResolvedValue({ data: [] });
  usersApi.getGroups.mockResolvedValue({ data: [{ id: 1, name: "All", description: null }] });
  usersApi.disable.mockResolvedValue({ data: {} });
  usersApi.enable.mockResolvedValue({ data: {} });
  groupsApi.list.mockResolvedValue({ data: [{ id: 1, name: "All", description: null }, { id: 10, name: "Soporte", description: null }] });
});

describe("Personas", () => {
  it("lists people with their groups as chips", async () => {
    renderPage();
    expect(await screen.findByText("juan")).toBeInTheDocument();
    expect(rows()).toHaveLength(4);
    expect(screen.getByText("All")).toBeInTheDocument();
    expect(screen.getByText("Debe cambiar la clave")).toBeInTheDocument();
  });

  it("filters the list from the summary tiles", async () => {
    renderPage();
    await screen.findByText("juan");
    const stats = within(screen.getByRole("group", { name: "Resumen de personas" }));
    expect(stats.getByRole("button", { name: "Personas: 4" })).toBeInTheDocument();

    await userEvent.click(stats.getByRole("button", { name: "Desactivadas: 1" }));
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("amalia")).toBeInTheDocument();
  });

  it("searches by name or email", async () => {
    renderPage();
    await screen.findByText("juan");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar personas" }), "exalink");
    expect(rows()).toHaveLength(1);
    expect(screen.getByText("juan@exalink.com")).toBeInTheDocument();
  });

  it("opens the account tab from a row action", async () => {
    renderPage();
    await screen.findByText("juan");
    await userEvent.click(screen.getByRole("button", { name: "Editar juan" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("region", { name: "Detalle de juan" })).toBeInTheDocument();
    expect(within(dialog).getByText("Datos de la cuenta")).toBeInTheDocument();
    expect(usersApi.update).not.toHaveBeenCalled();
  });

  it("shows groups and networks under Accesos", async () => {
    renderPage();
    await screen.findByText("juan");
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de juan" }));
    await userEvent.click(screen.getByRole("tab", { name: "Accesos" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("All")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Gestionar grupos" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Asignar red" })).toBeInTheDocument();
  });

  it("asks before deactivating and keeps the person", async () => {
    renderPage();
    await screen.findByText("juan");
    await userEvent.click(screen.getByRole("button", { name: "Desactivar juan" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("juan");
    expect(usersApi.disable).not.toHaveBeenCalled();

    await userEvent.click(within(dialog).getByRole("button", { name: "Desactivar" }));
    expect(usersApi.disable).toHaveBeenCalledWith(2);
  });

  it("never deactivates the main admin account", async () => {
    renderPage();
    await screen.findByText("admin");
    expect(screen.getByRole("button", { name: "Desactivar admin" })).toBeDisabled();
  });

  it("shows the dashboard role and MFA status of admin accounts", async () => {
    renderPage();
    await screen.findByText("olga");
    expect(screen.getByText("Operador")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver ficha de olga" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("MFA activo")).toBeInTheDocument();
  });

  it("lets a full admin change the role", async () => {
    renderPage();
    await screen.findByText("olga");
    await userEvent.click(screen.getByRole("button", { name: "Editar olga" }));
    const dialog = screen.getByRole("dialog");
    const select = within(dialog).getByLabelText("Rol en el panel");
    expect(select).toHaveValue("operator");
    expect(within(dialog).getByText(/Ve todo pero no puede cambiar nada/)).toBeInTheDocument();

    await userEvent.selectOptions(select, "viewer");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar cambios" }));
    expect(usersApi.update).toHaveBeenCalledWith(4, expect.objectContaining({ role: "viewer", is_admin: true }));
  });

  it("does not send the role when it did not change", async () => {
    renderPage();
    await screen.findByText("olga");
    await userEvent.click(screen.getByRole("button", { name: "Editar olga" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Guardar cambios" }));
    expect(usersApi.update).toHaveBeenCalledWith(4, expect.not.objectContaining({ role: expect.anything() }));
  });

  it("shows the server's message when the last admin can't be demoted", async () => {
    usersApi.update.mockRejectedValue({ response: { status: 400, data: { detail: "Cannot remove the last admin" } } });
    renderPage();
    await screen.findByText("olga");
    await userEvent.click(screen.getByRole("button", { name: "Editar admin" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByLabelText("Rol en el panel"), "viewer");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar cambios" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Cannot remove the last admin");
  });

  it("asks before resetting someone's second factor", async () => {
    renderPage();
    await screen.findByText("olga");
    await userEvent.click(screen.getByRole("button", { name: "Editar olga" }));
    await userEvent.click(screen.getByRole("button", { name: "Restablecer verificación en dos pasos" }));
    const confirm = screen.getByRole("dialog", { name: "¿Restablecer la verificación en dos pasos de olga?" });
    expect(authApi.mfaReset).not.toHaveBeenCalled();

    await userEvent.click(within(confirm).getByRole("button", { name: "Restablecer" }));
    expect(authApi.mfaReset).toHaveBeenCalledWith(4);
  });

  it("only shows the role to operators and viewers, without editing it", async () => {
    me.role = "operator";
    renderPage();
    await screen.findByText("olga");
    await userEvent.click(screen.getByRole("button", { name: "Editar olga" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByRole("combobox", { name: "Rol en el panel" })).toBeNull();
    expect(within(dialog).getByText("Solo un administrador puede cambiar el rol.")).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Restablecer verificación en dos pasos" })).toBeNull();
  });
});
