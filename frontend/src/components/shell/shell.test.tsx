import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "@/contexts/ThemeContext";
import { setLanguage } from "@/i18n";
import { AppShell } from "./AppShell";
import { sectionForPath } from "./nav";

vi.mock("@/api/alerts", async (orig) => ({
  ...(await orig<typeof import("@/api/alerts")>()),
  alertsApi: { list: vi.fn().mockResolvedValue({ data: [] }), ack: vi.fn(), checklist: vi.fn() },
}));
const me = vi.hoisted(() => ({ user: { username: "admin", is_admin: true } as Record<string, unknown> }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: me.user, logout: vi.fn(), refresh: vi.fn() }),
}));

let phone = false;
function stubViewport() {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q.includes("48rem") ? phone : false,
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }));
}

const PATHS = ["/", "/peers", "/networks", "/routes", "/users", "/groups", "/policies", "/ip-groups", "/logs", "/system",
  "/system/server", "/system/backup", "/system/ad", "/system/diagnostics", "/system/tokens"];

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
    <ThemeProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route element={<AppShell />}>
            {PATHS.map((p) => (
              <Route key={p} path={p} element={<p>page {p}</p>} />
            ))}
          </Route>
        </Routes>
      </MemoryRouter>
    </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("AppShell", () => {
  beforeEach(() => {
    phone = false;
    stubViewport();
    localStorage.clear();
    me.user = { username: "admin", is_admin: true };
    act(() => setLanguage("es"));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("shows the 7 sections in order in the rail", () => {
    renderAt("/peers");
    const rail = screen.getByRole("navigation", { name: "Navegación principal" });
    expect(within(rail).getAllByRole("link").map((a) => a.textContent)).toEqual([
      "Mapa", "Equipos", "Sitios", "Personas", "Firewall", "Actividad", "Ajustes",
    ]);
  });

  it("marks the section of a deep-linked old route and lists its sibling pages", () => {
    renderAt("/ip-groups");
    const rail = screen.getByRole("navigation", { name: "Navegación principal" });
    expect(within(rail).getByRole("link", { name: "Firewall" })).toHaveAttribute("aria-current", "page");
    const ctx = screen.getByRole("navigation", { name: "Secciones de Firewall" });
    expect(within(ctx).getByRole("link", { name: "Reglas" })).toHaveAttribute("href", "/policies");
    expect(within(ctx).getByRole("link", { name: "Recursos" })).toHaveAttribute("aria-current", "page");
  });

  it("has no context panel for single-page sections", () => {
    renderAt("/peers");
    expect(screen.queryByRole("navigation", { name: /Secciones de/ })).toBeNull();
    expect(screen.getByText("page /peers")).toBeInTheDocument();
  });

  it("switches theme and language from the user menu", async () => {
    renderAt("/peers");
    await userEvent.click(screen.getByRole("button", { name: "Menú de usuario" }));
    await userEvent.click(screen.getByRole("radio", { name: "Dracula" }));
    expect(document.documentElement.dataset.theme).toBe("dracula");
    await userEvent.click(screen.getByRole("radio", { name: "English" }));
    const rail = screen.getByRole("navigation", { name: "Main navigation" });
    expect(within(rail).getByRole("link", { name: "Devices" })).toBeInTheDocument();
  });

  it("opens the panel with the account identity first", async () => {
    renderAt("/peers");
    await userEvent.click(screen.getByRole("button", { name: "Menú de usuario" }));
    const panel = screen.getByRole("dialog", { name: "Menú de usuario" });
    // The name leads the panel; preferences and actions come after it.
    expect(within(panel).getByText("admin")).toBeInTheDocument();
    expect(within(panel).getByText("Administrador")).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "Cambiar contraseña" })).toBeInTheDocument();
  });

  it("shows a read-only badge for viewers, and the role in the menu", async () => {
    me.user = { username: "vera", is_admin: true, role: "viewer" };
    renderAt("/peers");
    expect(screen.getByText("Solo lectura", { selector: "span" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Menú de usuario" }));
    const panel = screen.getByRole("dialog", { name: "Menú de usuario" });
    expect(within(panel).getByText("Solo lectura")).toBeInTheDocument();
  });

  it("has no read-only badge for admins", () => {
    renderAt("/peers");
    expect(screen.queryByText("Solo lectura")).toBeNull();
  });

  it("opens two-step verification from the user menu", async () => {
    renderAt("/peers");
    await userEvent.click(screen.getByRole("button", { name: "Menú de usuario" }));
    await userEvent.click(screen.getByRole("button", { name: "Verificación en dos pasos" }));
    const dialog = screen.getByRole("dialog", { name: "Verificación en dos pasos" });
    expect(within(dialog).getByRole("button", { name: "Empezar" })).toBeInTheDocument();
  });

  it("returns focus to the user menu button when closed with Escape", async () => {
    renderAt("/peers");
    const button = screen.getByRole("button", { name: "Menú de usuario" });
    await userEvent.click(button);
    expect(screen.getByRole("dialog", { name: "Menú de usuario" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Menú de usuario" })).toBeNull();
    expect(button).toHaveFocus();
  });

  it("uses a bottom bar instead of the rail on phones", () => {
    phone = true;
    stubViewport();
    renderAt("/groups");
    const nav = screen.getByRole("navigation", { name: "Navegación principal" });
    expect(nav).toHaveAttribute("data-shell-region", "bottom-nav");
    expect(within(nav).getAllByRole("link")).toHaveLength(7);
  });
});

describe("page titles for 1.x pages", () => {
  beforeEach(() => {
    phone = false;
    stubViewport();
    act(() => setLanguage("es"));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("titles pages that have no header of their own", () => {
    renderAt("/groups");
    expect(screen.getByRole("heading", { level: 1, name: "Grupos" })).toBeInTheDocument();
  });

  it("leaves redesigned pages to render their own title", () => {
    renderAt("/peers");
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });
});

describe("sectionForPath", () => {
  it("maps old routes to their section", () => {
    expect(sectionForPath("/routes").id).toBe("sites");
    expect(sectionForPath("/groups").id).toBe("people");
    expect(sectionForPath("/").id).toBe("map");
  });

  it("falls back to the map for unknown paths", () => {
    expect(sectionForPath("/nope").id).toBe("map");
  });
});
