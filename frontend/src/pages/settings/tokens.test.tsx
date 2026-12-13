import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cliSnippet } from "@/api/tokens";
import { setLanguage } from "@/i18n";
import { TokensPage } from "./TokensPage";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn() }));
vi.mock("@/api/tokens", async (orig) => ({ ...(await orig<typeof import("@/api/tokens")>()), tokensApi: api }));

const TOKEN = {
  id: 3,
  name: "backup",
  prefix: "nlt_abcdefgh",
  created_at: "2026-12-01T10:00:00",
  last_used_at: null,
  expires_at: null,
  revoked_at: null,
  status: "active",
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TokensPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  act(() => setLanguage("es"));
  api.list.mockResolvedValue({ data: [] });
});

describe("cliSnippet", () => {
  it("downloads the CLI with the token and runs a first command", () => {
    const s = cliSnippet("https://vpn.example.com:7776", "nlt_x");
    expect(s).toContain("export NETLOOM_URL=https://vpn.example.com:7776");
    expect(s).toContain("export NETLOOM_TOKEN=nlt_x");
    expect(s).toContain('"$NETLOOM_URL/api/tokens/cli" -o netloomctl.py');
    expect(s).toContain("python3 netloomctl.py peers list");
  });
});

describe("TokensPage", () => {
  it("lists tokens by prefix, never the secret", async () => {
    api.list.mockResolvedValue({ data: [TOKEN] });
    renderPage();
    const row = (await screen.findByText("backup")).closest("tr")!;
    expect(within(row).getByText("nlt_abcdefgh…")).toBeInTheDocument();
    expect(within(row).getByText("Sin uso")).toBeInTheDocument();
    expect(within(row).getByText("Nunca")).toBeInTheDocument();
    expect(within(row).getByText("Activo")).toBeInTheDocument();
  });

  it("creates a token and shows it once", async () => {
    api.create.mockResolvedValue({ data: { ...TOKEN, id: 9, name: "ci", token: "nlt_supersecret" } });
    renderPage();
    await userEvent.click(screen.getByRole("button", { name: "Nuevo token" }));
    const dialog = await screen.findByRole("dialog", { name: "Nuevo token de API" });
    await userEvent.type(within(dialog).getByLabelText("Nombre del token"), "ci");
    await userEvent.selectOptions(within(dialog).getByLabelText("Vencimiento"), "30");
    await userEvent.click(within(dialog).getByRole("button", { name: "Crear token" }));
    expect(api.create).toHaveBeenCalledWith({ name: "ci", expires_in_days: 30 });
    expect(await within(dialog).findByLabelText("Token")).toHaveTextContent("nlt_supersecret");
    expect(within(dialog).getByText(/no lo vas a volver a ver/)).toBeInTheDocument();
    // Closing forgets it: reopening starts a fresh form, the secret is gone.
    await userEvent.click(within(dialog).getByRole("button", { name: "Listo, ya lo copié" }));
    expect(screen.queryByText("nlt_supersecret")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Nuevo token" }));
    const again = await screen.findByRole("dialog", { name: "Nuevo token de API" });
    expect(within(again).getByLabelText("Nombre del token")).toHaveValue("");
    expect(screen.queryByText("nlt_supersecret")).toBeNull();
  });

  it("asks before revoking a token", async () => {
    api.list.mockResolvedValue({ data: [TOKEN] });
    api.revoke.mockResolvedValue({});
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Revocar" }));
    expect(api.revoke).not.toHaveBeenCalled();
    const confirm = await screen.findByRole("dialog", { name: "¿Revocar el token «backup»?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Revocar" }));
    expect(api.revoke).toHaveBeenCalledWith(3);
  });

  it("hides revoke for tokens that are no longer active", async () => {
    api.list.mockResolvedValue({ data: [{ ...TOKEN, status: "revoked", revoked_at: "2026-12-02T10:00:00" }] });
    renderPage();
    expect(await screen.findByText("Revocado")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revocar" })).toBeNull();
  });
});
