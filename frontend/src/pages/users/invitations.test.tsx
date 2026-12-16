import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Invitation, IssuedInvitation } from "@/api/invitations";
import { setLanguage } from "@/i18n";
import { UsersPage } from "./UsersPage";
import { utcDate } from "./InvitationsSection";

const usersApi = vi.hoisted(() => ({ list: vi.fn(), getGroups: vi.fn(), getNetworks: vi.fn() }));
const groupsApi = vi.hoisted(() => ({ list: vi.fn() }));
const invitationsApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), resend: vi.fn(), revoke: vi.fn() }));
const me = vi.hoisted(() => ({ role: "admin" }));

vi.mock("@/api/users", () => ({ usersApi, groupsApi }));
vi.mock("@/api/invitations", () => ({ invitationsApi }));
vi.mock("@/api/auth", () => ({ authApi: { mfaReset: vi.fn() } }));
vi.mock("@/api/networks", () => ({ networksApi: { list: () => Promise.resolve({ data: [] }) } }));
const orgState = vi.hoisted(() => ({ multi: false, active: null as number | null }));
vi.mock("@/lib/useOrganizations", () => ({
  useOrganizations: () => ({
    orgs: orgState.multi ? [{ id: 1, name: "Default" }, { id: 2, name: "Otra" }] : [],
    multi: orgState.multi,
    superadmin: orgState.multi,
  }),
}));
vi.mock("@/lib/roles", async (orig) => ({
  ...(await orig<typeof import("@/lib/roles")>()),
  getActiveOrg: () => orgState.active,
}));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1, username: "admin", is_admin: true, role: me.role } }),
}));

const PENDING: Invitation = {
  id: 5,
  org_id: 1,
  org_name: "Default",
  email: "ana@acme.test",
  role: "user",
  groups: [{ id: 10, name: "Soporte" }],
  language: "es",
  status: "pending",
  created_at: "2026-12-16T10:00:00",
  expires_at: "2026-12-23T10:00:00",
  accepted_at: null,
  revoked_at: null,
  created_by_name: "admin",
  accepted_username: null,
  email_sent_at: null,
  email_error: null,
};

function issued(p: Partial<IssuedInvitation> = {}): IssuedInvitation {
  return { ...PENDING, token: "nli_x", invite_url: "https://vpn.acme.test/invite/nli_x", email_status: "not_configured", ...p };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <UsersPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  // Radix Checkbox measures itself; jsdom has no ResizeObserver.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  act(() => setLanguage("es"));
  me.role = "admin";
  orgState.multi = false;
  orgState.active = null;
  usersApi.list.mockResolvedValue({ data: [] });
  groupsApi.list.mockResolvedValue({ data: [{ id: 1, name: "All", description: null }, { id: 10, name: "Soporte", description: null }] });
  invitationsApi.list.mockResolvedValue({ data: [] });
});

describe("Invitar por email", () => {
  it("creates an invitation with role, groups, expiry and language, then shows the link once", async () => {
    invitationsApi.create.mockResolvedValue({ data: issued() });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    const submit = within(dialog).getByRole("button", { name: "Invitar" });
    expect(submit).toBeDisabled();
    // "All" is always granted: it is not offered.
    expect(within(dialog).queryByRole("checkbox", { name: "All" })).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Email"), "ana@acme.test");
    await userEvent.selectOptions(within(dialog).getByLabelText("Rol"), "operator");
    expect(within(dialog).getByText("Entra al panel y gestiona equipos.")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "Soporte" }));
    const days = within(dialog).getByLabelText("Vence en (días)");
    await userEvent.clear(days);
    await userEvent.type(days, "14");
    await userEvent.selectOptions(within(dialog).getByLabelText("Idioma del email"), "en");
    await userEvent.click(submit);
    expect(invitationsApi.create).toHaveBeenCalledWith({
      email: "ana@acme.test", role: "operator", group_ids: [10], expires_in_days: 14, language: "en",
    });
    expect(await within(dialog).findByText("Invitación lista")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Enlace de la invitación")).toHaveValue("https://vpn.acme.test/invite/nli_x");
    expect(within(dialog).getByText(/El envío de emails no está configurado/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Copiar enlace" })).toBeInTheDocument();
  });

  it("rejects an expiry outside 1–30 days", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Email"), "ana@acme.test");
    const days = within(dialog).getByLabelText("Vence en (días)");
    await userEvent.clear(days);
    await userEvent.type(days, "31");
    expect(within(dialog).getByRole("button", { name: "Invitar" })).toBeDisabled();
  });

  it("says when the email was sent or failed", async () => {
    invitationsApi.create.mockResolvedValue({ data: issued({ email_status: "failed", email_error: "Error SMTP: 554" }) });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Email"), "ana@acme.test");
    await userEvent.click(within(dialog).getByRole("button", { name: "Invitar" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("el email no salió: Error SMTP: 554");
  });

  it("shows the server's reason when it refuses", async () => {
    invitationsApi.create.mockRejectedValue({ response: { status: 409, data: { detail: "Ya hay una cuenta con ese email" } } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Email"), "root@acme.test");
    await userEvent.click(within(dialog).getByRole("button", { name: "Invitar" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Ya hay una cuenta con ese email");
  });

  it("is only offered to full admins", async () => {
    me.role = "operator";
    invitationsApi.list.mockResolvedValue({ data: [PENDING] });
    renderPage();
    expect(await screen.findByText("ana@acme.test")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Invitar por email" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reenviar" })).not.toBeInTheDocument();
  });
});

describe("Organizaciones", () => {
  beforeEach(() => {
    orgState.multi = true;
    groupsApi.list.mockResolvedValue({
      data: [
        { id: 10, name: "Soporte", description: null, org_id: 1 },
        { id: 20, name: "Ventas", description: null, org_id: 2 },
      ],
    });
  });

  it("viewing every organization: pick one, and only its groups are offered", async () => {
    invitationsApi.create.mockResolvedValue({ data: issued({ org_id: 2, org_name: "Otra" }) });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("checkbox", { name: "Soporte" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: "Ventas" })).not.toBeInTheDocument();
    await userEvent.selectOptions(within(dialog).getByLabelText("Organización"), "2");
    expect(within(dialog).getByRole("checkbox", { name: "Ventas" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: "Soporte" })).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Email"), "ana@acme.test");
    await userEvent.click(within(dialog).getByRole("button", { name: "Invitar" }));
    expect(invitationsApi.create).toHaveBeenCalledWith(expect.objectContaining({ org_id: 2 }));
    expect(await within(dialog).findByText("Organización: Otra")).toBeInTheDocument();
  });

  it("with an active organization there is no picker and no org_id is sent", async () => {
    orgState.active = 2;
    invitationsApi.create.mockResolvedValue({ data: issued() });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByLabelText("Organización")).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Email"), "ana@acme.test");
    await userEvent.click(within(dialog).getByRole("button", { name: "Invitar" }));
    expect(invitationsApi.create.mock.calls[0][0]).not.toHaveProperty("org_id");
  });

  it("cancelling restores the language", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Invitar por email" }));
    await userEvent.selectOptions(within(screen.getByRole("dialog")).getByLabelText("Idioma del email"), "en");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancelar" }));
    await userEvent.click(screen.getByRole("button", { name: "Invitar por email" }));
    expect(within(screen.getByRole("dialog")).getByLabelText("Idioma del email")).toHaveValue("es");
  });
});

describe("Invitaciones pendientes", () => {
  it("org admins see a generic email error", async () => {
    invitationsApi.list.mockResolvedValue({ data: [{ ...PENDING, email_error: "email_failed" }] });
    renderPage();
    expect(await screen.findByText(/el servidor de correo no la aceptó/)).toBeInTheDocument();
  });

  it("lists pending invitations with state, role, groups and expiry", async () => {
    invitationsApi.list.mockResolvedValue({
      data: [PENDING, { ...PENDING, id: 6, email: "old@acme.test", status: "accepted", accepted_username: "old" }],
    });
    renderPage();
    const item = (await screen.findByText("ana@acme.test")).closest("li")!;
    expect(within(item).getByText("Pendiente")).toBeInTheDocument();
    expect(within(item).getByText(/Usuario de VPN · Soporte/)).toBeInTheDocument();
    expect(within(item).getByText(/Vence:/)).toBeInTheDocument();
    expect(screen.queryByText("old@acme.test")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver también aceptadas, vencidas y revocadas" }));
    expect(screen.getByText("old@acme.test")).toBeInTheDocument();
    expect(screen.getByText("Aceptada como old")).toBeInTheDocument();
  });

  it("resends and shows the new link", async () => {
    invitationsApi.list.mockResolvedValue({ data: [PENDING] });
    invitationsApi.resend.mockResolvedValue({ data: issued({ email_status: "sent", invite_url: "https://vpn/invite/nli_new" }) });
    renderPage();
    await screen.findByText("ana@acme.test");
    await userEvent.click(screen.getByRole("button", { name: "Reenviar" }));
    expect(invitationsApi.resend).toHaveBeenCalledWith(5);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Enlace de la invitación")).toHaveValue("https://vpn/invite/nli_new");
    expect(within(dialog).getByText("Mandamos el email a ana@acme.test.")).toBeInTheDocument();
  });

  it("revokes only after confirming", async () => {
    invitationsApi.list.mockResolvedValue({ data: [PENDING] });
    invitationsApi.revoke.mockResolvedValue({ data: { ...PENDING, status: "revoked" } });
    renderPage();
    await screen.findByText("ana@acme.test");
    await userEvent.click(screen.getByRole("button", { name: "Revocar" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Revocar la invitación de ana@acme.test")).toBeInTheDocument();
    expect(invitationsApi.revoke).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Revocar" }));
    expect(invitationsApi.revoke).toHaveBeenCalledWith(5);
  });

  it("shows an email that did not go out", async () => {
    invitationsApi.list.mockResolvedValue({ data: [{ ...PENDING, email_error: "timeout" }] });
    renderPage();
    expect(await screen.findByText("El email no salió: timeout")).toBeInTheDocument();
  });
});

describe("utcDate", () => {
  it("reads naive server datetimes as UTC", () => {
    expect(utcDate("2026-12-16T10:00:00").toISOString()).toBe("2026-12-16T10:00:00.000Z");
    expect(utcDate("2026-12-16T10:00:00+00:00").toISOString()).toBe("2026-12-16T10:00:00.000Z");
  });
});
