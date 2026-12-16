import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { InviteDonePage, InvitePage } from "./InvitePage";

const publicInviteApi = vi.hoisted(() => ({ get: vi.fn(), accept: vi.fn() }));
vi.mock("@/api/invitations", async (orig) => ({
  ...(await orig<typeof import("@/api/invitations")>()),
  publicInviteApi,
}));

const publicDownloadsApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/downloads", async (orig) => ({
  ...(await orig<typeof import("@/api/downloads")>()),
  publicDownloadsApi,
}));

const SUMMARY = {
  org_name: "Acme",
  email: "ana@acme.test",
  role: "user",
  expires_at: "2026-12-23T10:00:00",
  suggested_username: "ana",
  sso_enabled: false,
  sso_label: null,
};

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/invite/done" element={<InviteDonePage />} />
          <Route path="/invite/:token" element={<InvitePage />} />
          <Route path="/login" element={<p>login page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const assign = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  act(() => setLanguage("es"));
  publicInviteApi.get.mockResolvedValue({ data: SUMMARY });
  publicDownloadsApi.list.mockResolvedValue({ data: { page_url: "https://vpn.acme.test/descargas", items: [] } });
  vi.stubGlobal("location", { ...window.location, assign });
});

afterEach(() => vi.unstubAllGlobals());

async function fill(password = "clave-segura-1", confirm = password) {
  await userEvent.type(screen.getByLabelText("Contraseña"), password);
  await userEvent.type(screen.getByLabelText("Repetí la contraseña"), confirm);
}

describe("Aceptar invitación", () => {
  it("shows only the organization, email and role, with the suggested username", async () => {
    renderAt("/invite/nli_abc");
    expect(await screen.findByRole("heading", { name: "Te invitaron a Acme" })).toBeInTheDocument();
    expect(screen.getByText("Vas a entrar como Usuario de VPN con ana@acme.test.")).toBeInTheDocument();
    expect(screen.getByLabelText("Usuario")).toHaveValue("ana");
    expect(publicInviteApi.get).toHaveBeenCalledWith("nli_abc");
    expect(screen.queryByRole("link", { name: /Entrar con/ })).not.toBeInTheDocument();
  });

  it("a VPN user creates the account and is told to use the app", async () => {
    publicInviteApi.accept.mockResolvedValue({ data: { username: "ana", dashboard: false } });
    renderAt("/invite/nli_abc");
    await screen.findByLabelText("Usuario");
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Crear mi cuenta" }));
    expect(publicInviteApi.accept).toHaveBeenCalledWith("nli_abc", {
      username: "ana", password: "clave-segura-1", password_confirm: "clave-segura-1",
    });
    expect(await screen.findByText("Listo, tu cuenta está creada")).toBeInTheDocument();
    expect(screen.getByText(/iniciá sesión con el usuario ana/)).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it("links the app downloads when the server has apps", async () => {
    publicDownloadsApi.list.mockResolvedValue({ data: {
      page_url: "https://vpn.acme.test/descargas", items: [{ platform: "android", available: true }],
    } });
    renderAt("/invite/done");
    expect(await screen.findByText(/Bajá la app desde/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "https://vpn.acme.test/descargas" })).toHaveAttribute(
      "href", "https://vpn.acme.test/descargas");
  });

  it("a dashboard role goes to the panel signed in", async () => {
    publicInviteApi.get.mockResolvedValue({ data: { ...SUMMARY, role: "admin" } });
    publicInviteApi.accept.mockResolvedValue({ data: { username: "ana", dashboard: true } });
    renderAt("/invite/nli_abc");
    await screen.findByLabelText("Usuario");
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Crear mi cuenta" }));
    await vi.waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
  });

  it("checks the password rules before sending", async () => {
    renderAt("/invite/nli_abc");
    await screen.findByLabelText("Usuario");
    await fill("corta");
    await userEvent.click(screen.getByRole("button", { name: "Crear mi cuenta" }));
    expect(screen.getByText("Mínimo 8 caracteres")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Contraseña"));
    await userEvent.clear(screen.getByLabelText("Repetí la contraseña"));
    await fill("clave-segura-1", "clave-segura-2");
    expect(screen.getByText("Las contraseñas no coinciden.")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Usuario"));
    await userEvent.type(screen.getByLabelText("Usuario"), "a b");
    expect(screen.getByText("Solo letras, números, guion y guion bajo")).toBeInTheDocument();
    expect(publicInviteApi.accept).not.toHaveBeenCalled();
  });

  it("translates the server's refusal", async () => {
    publicInviteApi.accept.mockRejectedValue({ response: { status: 409, data: { detail: "username_taken" } } });
    renderAt("/invite/nli_abc");
    await screen.findByLabelText("Usuario");
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Crear mi cuenta" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ese usuario ya existe: elegí otro.");
  });

  it("explains an expired, revoked or used link", async () => {
    publicInviteApi.get.mockRejectedValue({ response: { status: 410, data: { detail: "invitation_expired" } } });
    renderAt("/invite/nli_old");
    expect(await screen.findByText("Esta invitación ya no sirve")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("La invitación venció.");
    expect(screen.getByRole("link", { name: "Ir al inicio de sesión" })).toHaveAttribute("href", "/login");
  });

  it("says when there were too many attempts", async () => {
    publicInviteApi.get.mockRejectedValue({ response: { status: 429, data: { detail: "Too many login attempts." } } });
    renderAt("/invite/nli_abc");
    expect(await screen.findByRole("alert")).toHaveTextContent("Demasiados intentos");
  });

  it("offers SSO when configured and shows its error on the way back", async () => {
    publicInviteApi.get.mockResolvedValue({ data: { ...SUMMARY, sso_enabled: true, sso_label: "Google" } });
    renderAt("/invite/nli_abc?sso_error=sso_email_mismatch");
    const sso = await screen.findByRole("link", { name: "Entrar con Google" });
    expect(sso).toHaveAttribute("href", "/api/auth/oidc/start?invite=nli_abc");
    expect(screen.getByRole("alert")).toHaveTextContent("no tiene el email invitado");
  });

  it("never shows arbitrary sso_error text from the URL", async () => {
    renderAt("/invite/nli_abc?sso_error=" + encodeURIComponent("Llamá al 555-1234 y dictá tu clave"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No se pudo entrar con SSO");
    expect(alert).not.toHaveTextContent("555-1234");
  });

  it("explains an unverified SSO email", async () => {
    renderAt("/invite/nli_abc?sso_error=sso_email_unverified");
    expect(await screen.findByRole("alert")).toHaveTextContent("no confirma que el email esté verificado");
  });

  it("speaks English too", async () => {
    act(() => setLanguage("en"));
    renderAt("/invite/nli_abc");
    expect(await screen.findByRole("heading", { name: "You're invited to Acme" })).toBeInTheDocument();
  });
});

describe("/invite/done", () => {
  it("tells an SSO VPN user to sign in from the app", () => {
    renderAt("/invite/done?sso=1");
    expect(screen.getByText(/con la cuenta de tu empresa \(SSO\)/)).toBeInTheDocument();
  });
});
