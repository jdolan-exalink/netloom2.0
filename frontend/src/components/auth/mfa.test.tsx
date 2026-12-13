import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RequireAuth } from "@/App";
import { setLanguage } from "@/i18n";
import { MfaDialog } from "./MfaDialog";
import { MfaSetup } from "./MfaSetup";
import { MfaSetupScreen } from "./MfaSetupScreen";

const authApi = vi.hoisted(() => ({
  mfaSetup: vi.fn(),
  mfaEnable: vi.fn(),
  mfaDisable: vi.fn(),
}));
const auth = vi.hoisted(() => ({
  user: null as Record<string, unknown> | null,
  refresh: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("@/api/auth", () => ({ authApi }));
vi.mock("@/api/system", () => ({
  systemApi: { health: () => Promise.resolve({ data: { is_initialized: true } }) },
}));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: auth.user,
    isLoading: false,
    isAuthenticated: auth.user !== null,
    refresh: auth.refresh,
    logout: auth.logout,
  }),
}));

const SVG = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h8v8H0z"/></svg>';
const CODES = ["aaa111-bbb222", "ccc333-ddd444", "eee555-fff666", "ggg777-hhh888",
  "iii999-jjj000", "kkk111-lll222", "mmm333-nnn444", "ooo555-ppp666"];

function wrap(ui: React.ReactNode, path = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  act(() => setLanguage("es"));
  Object.values(authApi).forEach((f) => f.mockReset());
  auth.refresh.mockReset().mockResolvedValue(undefined);
  auth.logout.mockReset().mockResolvedValue(undefined);
  auth.user = { id: 1, username: "ana", is_admin: true, role: "admin", totp_enabled: false };
  authApi.mfaSetup.mockResolvedValue({ data: { secret: "JBSWY3DPEHPK3PXP", uri: "otpauth://totp/x", qr_svg: SVG } });
  authApi.mfaEnable.mockResolvedValue({ data: { recovery_codes: CODES } });
});

describe("MfaSetup", () => {
  it("shows the QR as an image and the manual key, then the recovery codes", async () => {
    const onDone = vi.fn();
    wrap(<MfaSetup onDone={onDone} />);
    await userEvent.click(screen.getByRole("button", { name: "Empezar" }));

    const qr = await screen.findByRole("img", { name: "Código QR para la app de autenticación" });
    expect(qr.getAttribute("src")).toBe(`data:image/svg+xml;utf8,${encodeURIComponent(SVG)}`);
    expect(document.querySelector("svg path[d='M0 0h8v8H0z']")).toBeNull(); // never injected as markup
    expect(screen.getByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();

    const code = screen.getByLabelText("Código de 6 dígitos");
    expect(code).toHaveAttribute("autocomplete", "one-time-code");
    await userEvent.type(code, "123456");
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    expect(authApi.mfaEnable).toHaveBeenCalledWith("123456");

    const list = await screen.findByRole("list", { name: "Códigos de recuperación" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(8);
    expect(screen.getByRole("button", { name: "Copiar" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Descargar" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Listo, ya los guardé" }));
    expect(onDone).toHaveBeenCalled();
  });

  it("shows the server's message on a wrong code", async () => {
    authApi.mfaEnable.mockRejectedValue({ response: { status: 400, data: { detail: "El código no es válido. Revisá la hora del teléfono." } } });
    wrap(<MfaSetup onDone={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Empezar" }));
    await userEvent.type(await screen.findByLabelText("Código de 6 dígitos"), "999999");
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Revisá la hora del teléfono");
    expect(screen.queryByRole("list", { name: "Códigos de recuperación" })).toBeNull();
  });
});

describe("forced MFA setup", () => {
  function renderApp() {
    return wrap(
      <Routes>
        <Route path="/mfa-setup" element={<MfaSetupScreen />} />
        <Route path="/" element={<RequireAuth><p>la app</p></RequireAuth>} />
      </Routes>,
    );
  }

  it("replaces the app with the setup screen when mfa_setup_required", async () => {
    auth.user = { ...auth.user, mfa_setup_required: true };
    renderApp();
    expect(await screen.findByText("Configurá la verificación en dos pasos")).toBeInTheDocument();
    expect(screen.queryByText("la app")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Empezar" }));
    await userEvent.type(await screen.findByLabelText("Código de 6 dígitos"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Activar" }));
    auth.user = { ...auth.user, mfa_setup_required: false, totp_enabled: true };
    await userEvent.click(await screen.findByRole("button", { name: "Listo, ya los guardé" }));
    expect(auth.refresh).toHaveBeenCalled();
  });

  it("lets the app through otherwise", async () => {
    renderApp();
    expect(await screen.findByText("la app")).toBeInTheDocument();
  });
});

describe("account security dialog", () => {
  it("offers the setup when MFA is off", () => {
    wrap(<MfaDialog open onOpenChange={vi.fn()} />);
    const dialog = screen.getByRole("dialog", { name: "Verificación en dos pasos" });
    expect(within(dialog).getByRole("button", { name: "Empezar" })).toBeInTheDocument();
  });

  it("shows the status and turns it off with password and code", async () => {
    auth.user = { ...auth.user, totp_enabled: true };
    authApi.mfaDisable.mockResolvedValue({ data: { detail: "ok" } });
    const onOpenChange = vi.fn();
    wrap(<MfaDialog open onOpenChange={onOpenChange} />);
    expect(screen.getByText("La verificación en dos pasos está activa en tu cuenta.")).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Contraseña"), "secret123");
    await userEvent.type(screen.getByLabelText("Código"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Desactivar" }));
    expect(authApi.mfaDisable).toHaveBeenCalledWith("secret123", "123456");
    await vi.waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(auth.refresh).toHaveBeenCalled();
  });
});
