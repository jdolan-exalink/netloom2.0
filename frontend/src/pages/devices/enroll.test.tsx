import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { installCommand, installScript, macosCommand, UnsafeInstallValue, windowsCommand } from "@/api/enrollment";
import { EnrollDialog } from "./EnrollDialog";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn(), installInfo: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi: api }));
vi.mock("@/api/networks", () => ({ groupsApi: { list: () => Promise.resolve({ data: [{ id: 5, name: "servidores" }] }) } }));

const INFO = { client_api_url: "https://vpn.example.com:7772", cert_sha256: "ab".repeat(32), spki_pin: "sha256//PIN=" };

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <EnrollDialog open onClose={() => {}} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.installInfo.mockResolvedValue({ data: INFO });
  api.list.mockResolvedValue({ data: [] });
});

describe("installScript", () => {
  it("pins the certificate for the download and the agent", () => {
    const s = installScript(INFO, "nlek_abc", "ignored");
    expect(s).toContain("curl -fsS --pinnedpubkey 'sha256//PIN=' -k 'https://vpn.example.com:7772/api/v1/client/agent/linux'");
    expect(s).toContain(`NETLOOM_CERT_SHA256=${"ab".repeat(32)}`);
    expect(s).toContain("NETLOOM_ENROLL_KEY=nlek_abc");
    expect(s).toContain("umask 077");
    expect(s).toContain("systemctl enable --now netloom-agent");
  });

  it("falls back to the page host when the server has no endpoint", () => {
    const s = installScript({ client_api_url: null, cert_sha256: null, spki_pin: null }, "nlek_x", "10.0.0.1");
    expect(s).toContain("NETLOOM_URL=https://10.0.0.1:7772");
    expect(s).not.toContain("NETLOOM_CERT_SHA256");
  });
});

describe("desktop install commands", () => {
  it("windows checks the certificate fingerprint and runs the installer with parameters", () => {
    const s = windowsCommand(INFO, "nlek_abc", "ignored");
    expect(s).toContain("GetRawCertData()");
    expect(s).toContain(`-eq '${"ab".repeat(32)}'`);
    expect(s).toContain(
      `& ([scriptblock]::Create((irm 'https://vpn.example.com:7772/api/v1/client/agent/install/windows'))) -Url 'https://vpn.example.com:7772' -EnrollKey 'nlek_abc' -CertSha256 '${"ab".repeat(32)}'`,
    );
  });

  it("macos pipes the pinned installer into sudo bash", () => {
    expect(macosCommand(INFO, "nlek_abc", "ignored")).toBe(
      "curl -fsS --pinnedpubkey 'sha256//PIN=' -k 'https://vpn.example.com:7772/api/v1/client/agent/install/macos' | sudo bash -s -- " +
        `--url 'https://vpn.example.com:7772' --enroll-key 'nlek_abc' --cert-sha256 '${"ab".repeat(32)}' --spki-pin 'sha256//PIN='`,
    );
  });

  it("refuses to build a command from values that could break out of the quotes", () => {
    for (const platform of ["linux", "windows", "macos"] as const) {
      expect(() => installCommand(platform, INFO, "nlek_a'; rm -rf / #", "x")).toThrow(UnsafeInstallValue);
      expect(() => installCommand(platform, { ...INFO, client_api_url: "https://x$(id)" }, "nlek_a", "x")).toThrow(UnsafeInstallValue);
      expect(() => installCommand(platform, { ...INFO, cert_sha256: "ab'" }, "nlek_a", "x")).toThrow(UnsafeInstallValue);
      expect(() => installCommand(platform, { ...INFO, spki_pin: "sha256//a' -o x" }, "nlek_a", "x")).toThrow(UnsafeInstallValue);
    }
  });
});

describe("EnrollDialog", () => {
  it("shows the command for each platform and the QR route for phones", async () => {
    api.create.mockResolvedValue({ data: { id: 1, name: "web", key: "nlek_secret" } });
    renderDialog();
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "web");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(await screen.findByRole("tab", { name: "Linux" })).toHaveAttribute("aria-selected", "true");

    await userEvent.click(screen.getByRole("tab", { name: "Windows" }));
    expect(screen.getByRole("tab", { name: "Windows" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("Instalación en Windows (PowerShell como administrador)")).toHaveTextContent("-EnrollKey 'nlek_secret'");
    expect(screen.getByText(/sin enlaces directos entre equipos/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "macOS" }));
    expect(screen.getByLabelText("Instalación en macOS (Terminal)")).toHaveTextContent("sudo bash -s -- --url 'https://vpn.example.com:7772' --enroll-key 'nlek_secret'");

    await userEvent.click(screen.getByRole("tab", { name: "Teléfono" }));
    expect(screen.getByText(/escaneá el QR con la app WireGuard/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Instalación en/)).not.toBeInTheDocument();
  });

  it("shows an error instead of a command when the server URL is unsafe", async () => {
    api.installInfo.mockResolvedValue({ data: { ...INFO, client_api_url: "https://vpn'; reboot" } });
    api.create.mockResolvedValue({ data: { id: 1, name: "web", key: "nlek_secret" } });
    renderDialog();
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "web");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(await screen.findByText(/caracteres no permitidos/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Instalación en/)).not.toBeInTheDocument();
  });

  it("creates a single-use key with the picked groups and shows it once with the command", async () => {
    api.create.mockResolvedValue({ data: { id: 1, name: "web", key: "nlek_secret" } });
    renderDialog();
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "web");
    await userEvent.click(await screen.findByRole("button", { name: "servidores" }));
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ name: "web", reusable: false, group_ids: [5], expires_in_hours: 24 }));
    expect(await screen.findByLabelText("Clave de alta")).toHaveTextContent("nlek_secret");
    expect(screen.getByLabelText("Instalación en Linux (pegalo como root)")).toHaveTextContent("NETLOOM_ENROLL_KEY=nlek_secret");
    expect(screen.getByText(/no se vuelve a mostrar/)).toBeInTheDocument();
  });

  it("asks before revoking a key", async () => {
    api.list.mockResolvedValue({ data: [{ id: 3, name: "planta", key_prefix: "nlek_abcdef", uses: 1, max_uses: null, status: "active" }] });
    api.revoke.mockResolvedValue({});
    renderDialog();
    await userEvent.click(await screen.findByRole("button", { name: "Revocar" }));
    expect(api.revoke).not.toHaveBeenCalled();
    const confirm = await screen.findByRole("dialog", { name: "¿Revocar la clave «planta»?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Revocar" }));
    expect(api.revoke).toHaveBeenCalledWith(3);
  });
});
