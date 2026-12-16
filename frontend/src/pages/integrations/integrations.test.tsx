import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { IntegrationsPage } from "./IntegrationsPage";

const systemApi = vi.hoisted(() => ({
  getSso: vi.fn(), getADConfig: vi.fn(),
  listDeviceIntegrations: vi.fn(), createDeviceIntegration: vi.fn(), updateDeviceIntegration: vi.fn(),
  deleteDeviceIntegration: vi.fn(), syncDeviceIntegration: vi.fn(), rotateDeviceIntegrationToken: vi.fn(),
}));
vi.mock("@/api/system", () => ({ systemApi }));
const scimApi = vi.hoisted(() => ({ listTokens: vi.fn() }));
vi.mock("@/api/scim", () => ({ scimApi }));
const tokensApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/tokens", () => ({ tokensApi }));
const eventExportApi = vi.hoisted(() => ({ list: vi.fn() }));
vi.mock("@/api/event-export", () => ({ eventExportApi }));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <IntegrationsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const card = (name: string) => screen.getByRole("region", { name });

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  systemApi.getSso.mockResolvedValue({ data: { oidc_enabled: true } });
  systemApi.getADConfig.mockResolvedValue({ data: { ad_enabled: false } });
  systemApi.listDeviceIntegrations.mockResolvedValue({ data: [] });
  scimApi.listTokens.mockResolvedValue({ data: [{ id: 1 }] });
  tokensApi.list.mockRejectedValue(new Error("boom"));
  eventExportApi.list.mockResolvedValue({ data: [
    { id: 1, enabled: false, status: { last_error: "HTTP 500" } },
    { id: 2, enabled: true, status: { last_error: null } },
  ] });
});

describe("Integraciones", () => {
  it("groups the cards and says which ones are set up", async () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Integraciones" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Identidad" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Postura del equipo" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Automatización y métricas" })).toBeInTheDocument();
    expect(await within(card("SSO (OpenID Connect)")).findByText("Conectada")).toBeInTheDocument();
    expect(await within(card("SCIM")).findByText("Conectada")).toBeInTheDocument();
    expect(await within(card("Active Directory")).findByText("Sin configurar")).toBeInTheDocument();
  });

  it("links each card to where it is set up", async () => {
    renderPage();
    expect(within(card("SSO (OpenID Connect)")).getByRole("link", { name: "Configurar" })).toHaveAttribute("href", "/system/sso");
    expect(within(card("Active Directory")).getByRole("link", { name: "Configurar" })).toHaveAttribute("href", "/system/ad");
    expect(within(card("API y netloomctl")).getByRole("link", { name: "Configurar" })).toHaveAttribute("href", "/system/tokens");
    expect(within(card("Terraform")).getByRole("link", { name: /Ver la guía/ })).toHaveAttribute("href", expect.stringContaining("docs/TERRAFORM.md"));
    expect(within(card("Prometheus")).getByText(/\/metrics$/)).toBeInTheDocument();
    expect(within(card("Exportar eventos (SIEM)")).getByRole("link", { name: "Configurar" })).toHaveAttribute("href", "/system/siem");
  });

  it("shows event export as connected when a destination is active", async () => {
    renderPage();
    expect(await within(card("Exportar eventos (SIEM)")).findByText("Conectada")).toBeInTheDocument();
  });

  it("shows event export as not set up when every destination is paused", async () => {
    eventExportApi.list.mockResolvedValue({ data: [{ id: 1, enabled: false, status: { last_error: null } }] });
    renderPage();
    expect(await within(card("Exportar eventos (SIEM)")).findByText("Sin configurar")).toBeInTheDocument();
  });

  it("shows event export as failing when every active destination is failing", async () => {
    eventExportApi.list.mockResolvedValue({ data: [
      { id: 1, enabled: true, status: { last_error: "HTTP 503" } },
      { id: 2, enabled: true, status: { last_error: "Tiempo de espera agotado (10 s)" } },
      { id: 3, enabled: false, status: { last_error: null } },
    ] });
    renderPage();
    expect(await within(card("Exportar eventos (SIEM)")).findByText("Con errores")).toBeInTheDocument();
  });

  it("shows MDM/EDR here and survives a failing request", async () => {
    renderPage();
    expect(within(card("API y netloomctl")).queryByText("Sin datos")).toBeNull();
    expect(await screen.findByRole("heading", { name: "MDM / EDR" })).toBeInTheDocument();
    expect(await within(card("API y netloomctl")).findByText("Sin datos")).toBeInTheDocument();
  });
});
