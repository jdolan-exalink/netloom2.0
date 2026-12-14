import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { OrganizationsPage } from "./OrganizationsPage";

const organizationsApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }));
vi.mock("@/api/organizations", async (orig) => ({
  ...(await orig<typeof import("@/api/organizations")>()),
  organizationsApi,
}));

const ORGS = [
  { id: 1, name: "Default", slug: "default", description: null, created_at: "", updated_at: "", user_count: 3, peer_count: 4 },
  { id: 2, name: "Acme", slug: "acme", description: "Cliente Acme", created_at: "", updated_at: "", user_count: 1, peer_count: 2 },
];

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <OrganizationsPage />
    </QueryClientProvider>,
  );
}

describe("OrganizationsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    organizationsApi.list.mockResolvedValue({ data: ORGS });
    act(() => setLanguage("es"));
  });

  it("lists organizations with their counts; Default cannot be deleted", async () => {
    renderPage();
    const acme = (await screen.findByText("Acme")).closest("tr")!;
    expect(within(acme).getByText("acme")).toBeInTheDocument();
    expect(within(acme).getByText("1")).toBeInTheDocument();
    expect(within(acme).getByText("2")).toBeInTheDocument();
    expect(screen.getByText("Predeterminada")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Eliminar Default" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Eliminar Acme" })).toBeEnabled();
  });

  it("creates an organization", async () => {
    organizationsApi.create.mockResolvedValue({ data: { ...ORGS[1], id: 3, name: "Beta", slug: "beta" } });
    renderPage();
    await screen.findByText("Acme");
    await userEvent.click(screen.getByRole("button", { name: "Nueva organización" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Nombre"), "Beta");
    await userEvent.click(within(dialog).getByRole("button", { name: "Crear" }));
    expect(organizationsApi.create).toHaveBeenCalledWith({ name: "Beta", slug: undefined, description: null, email_domains: null });
  });

  it("shows the server's reason when a delete is refused (409)", async () => {
    organizationsApi.remove.mockRejectedValue({
      response: { status: 409, data: { detail: "La organización todavía tiene personas o equipos" } },
    });
    renderPage();
    await screen.findByText("Acme");
    await userEvent.click(screen.getByRole("button", { name: "Eliminar Acme" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Eliminar" }));
    expect(organizationsApi.remove).toHaveBeenCalledWith(2);
    expect(await screen.findByRole("alert")).toHaveTextContent("La organización todavía tiene personas o equipos");
  });
});
