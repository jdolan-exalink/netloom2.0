import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LoginForm } from "./LoginForm";

const login = vi.hoisted(() => vi.fn());

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ login }) }));
vi.mock("@/api/version", () => ({ versionApi: { get: () => Promise.resolve({ data: { version: "2.0.0" } }) } }));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/login"]}>
        <LoginForm />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  login.mockReset();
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
