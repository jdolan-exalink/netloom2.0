import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LoginForm } from "./LoginForm";

const login = vi.hoisted(() => vi.fn());
const authApi = vi.hoisted(() => ({ oidcInfo: vi.fn() }));

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ login }) }));
vi.mock("@/api/auth", () => ({ authApi, OIDC_START_URL: "/api/auth/oidc/start" }));
vi.mock("@/api/version", () => ({ versionApi: { get: () => Promise.resolve({ data: { version: "2.0.0" } }) } }));

function renderPage(path = "/login") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<LoginForm />} />
          <Route path="/mfa-setup" element={<p>pantalla de MFA</p>} />
          <Route path="/" element={<p>inicio</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  login.mockReset();
  authApi.oidcInfo.mockReset();
  authApi.oidcInfo.mockResolvedValue({ data: { enabled: false, label: null } });
  login.mockResolvedValue({ data: { id: 1, username: "admin", must_change_password: false, onboarding_completed: true, is_admin: true } });
});

describe("Login", () => {
  it("stays calm: no theme, language or auth-method controls", async () => {
    renderPage();
    expect(await screen.findByLabelText("Usuario")).toBeInTheDocument();
    expect(screen.getByLabelText("Contraseña")).toBeInTheDocument();

    // Those live inside the app, in the user menu.
    expect(screen.queryByRole("radiogroup", { name: "Tema" })).toBeNull();
    expect(screen.queryByRole("radiogroup", { name: "Idioma" })).toBeNull();
    expect(screen.queryByRole("radio", { name: "AD" })).toBeNull();
    expect(screen.queryByRole("radio", { name: "Local" })).toBeNull();
  });

  it("remembers and shows the last user", async () => {
    localStorage.setItem("netloom.lastUser", "admin");
    renderPage();

    const chip = await screen.findByText(/Último usuario/);
    expect(chip).toHaveTextContent("admin");
    expect(screen.getByLabelText("Usuario")).toHaveValue("admin");
  });

  it("signs in with the default method and stores the username", async () => {
    renderPage();
    await userEvent.type(await screen.findByLabelText("Usuario"), "ana");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: "Ingresar" }));

    expect(login).toHaveBeenCalledWith("ana", "secret123", "auto");
    expect(localStorage.getItem("netloom.lastUser")).toBe("ana");
  });
});

const apiError = (status: number, detail: string) => ({ response: { status, data: { detail } } });

describe("Login: second factor", () => {
  async function passwordStep() {
    renderPage();
    await userEvent.type(await screen.findByLabelText("Usuario"), "ana");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: "Ingresar" }));
  }

  it("asks for the 6-digit code after mfa_required and sends it as otp", async () => {
    login.mockRejectedValueOnce(apiError(401, "mfa_required"));
    await passwordStep();

    const code = await screen.findByLabelText("Código de verificación");
    expect(code).toHaveAttribute("autocomplete", "one-time-code");
    expect(code).toHaveAttribute("inputmode", "numeric");
    expect(screen.queryByLabelText("Contraseña")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();

    await userEvent.type(code, "123456");
    await userEvent.click(screen.getByRole("button", { name: "Verificar" }));
    expect(login).toHaveBeenLastCalledWith("ana", "secret123", "auto", "123456");
    expect(localStorage.getItem("netloom.lastUser")).toBe("ana");
  });

  it("shows a clear error on mfa_invalid and empties the code", async () => {
    login.mockRejectedValueOnce(apiError(401, "mfa_required")).mockRejectedValueOnce(apiError(401, "mfa_invalid"));
    await passwordStep();
    const code = await screen.findByLabelText("Código de verificación");
    await userEvent.type(code, "000000");
    await userEvent.click(screen.getByRole("button", { name: "Verificar" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("El código no es válido");
    expect(screen.getByLabelText("Código de verificación")).toHaveValue("");
  });

  it("switches to a recovery code (plain text input)", async () => {
    login.mockRejectedValueOnce(apiError(401, "mfa_required"));
    await passwordStep();
    await screen.findByLabelText("Código de verificación");
    await userEvent.click(screen.getByRole("button", { name: "Usar un código de recuperación" }));

    const input = screen.getByLabelText("Código de recuperación");
    expect(input).not.toHaveAttribute("inputmode");
    await userEvent.type(input, "abc123-def456");
    await userEvent.click(screen.getByRole("button", { name: "Verificar" }));
    expect(login).toHaveBeenLastCalledWith("ana", "secret123", "auto", "abc123-def456");
  });

  it("goes to the forced MFA setup when the server requires it", async () => {
    login.mockResolvedValueOnce({ username: "ana", must_change_password: false, mfa_setup_required: true });
    renderPage();
    await userEvent.type(await screen.findByLabelText("Usuario"), "ana");
    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.click(screen.getByRole("button", { name: "Ingresar" }));
    expect(await screen.findByText("pantalla de MFA")).toBeInTheDocument();
  });
});

describe("Login: single sign-on", () => {
  it("shows the SSO button as a plain link to the start URL", async () => {
    authApi.oidcInfo.mockResolvedValue({ data: { enabled: true, label: "Microsoft" } });
    renderPage();
    const link = await screen.findByRole("link", { name: "Entrar con Microsoft" });
    expect(link).toHaveAttribute("href", "/api/auth/oidc/start");
  });

  it("has no SSO button when it is off", async () => {
    renderPage();
    await screen.findByLabelText("Usuario");
    expect(screen.queryByRole("link", { name: /Entrar con/ })).toBeNull();
  });

  it("shows the sso_error the backend redirected with", async () => {
    renderPage("/login?sso_error=Tu%20cuenta%20no%20tiene%20acceso");
    expect(await screen.findByRole("alert")).toHaveTextContent("No se pudo entrar con SSO: Tu cuenta no tiene acceso");
  });
});
