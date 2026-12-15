import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { DeviceIntegrations } from "./DeviceIntegrations";

const systemApi = vi.hoisted(() => ({
  listDeviceIntegrations: vi.fn(), createDeviceIntegration: vi.fn(), updateDeviceIntegration: vi.fn(),
  deleteDeviceIntegration: vi.fn(), syncDeviceIntegration: vi.fn(), rotateDeviceIntegrationToken: vi.fn(),
}));
vi.mock("@/api/system", () => ({ systemApi }));

const INTUNE = {
  id: 1, provider: "intune", name: "Intune", enabled: true, config: { tenant_id: "t", client_id: "c" },
  has_secret: true, last_sync_at: "2026-12-15T11:45:00", last_error: null, device_count: 42,
};

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><DeviceIntegrations /></QueryClientProvider>);
}

beforeEach(() => {
  act(() => setLanguage("es"));
  systemApi.listDeviceIntegrations.mockResolvedValue({ data: [INTUNE] });
  systemApi.syncDeviceIntegration.mockResolvedValue({ data: { ...INTUNE, device_count: 43 } });
});

describe("MDM / EDR", () => {
  it("lists integrations with their last sync and error", async () => {
    systemApi.listDeviceIntegrations.mockResolvedValue({ data: [INTUNE, {
      ...INTUNE, id: 2, provider: "crowdstrike", name: "Falcon", last_error: "HTTPStatusError: 401", device_count: 0 }] });
    renderIt();
    const row = (await screen.findByText("Intune")).closest("li")!;
    expect(within(row).getByText(/42 equipos/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("HTTPStatusError: 401");
  });

  it("syncs now", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Sincronizar Intune ahora" }));
    expect(systemApi.syncDeviceIntegration).toHaveBeenCalledWith(1);
  });

  it("adds Intune with its tenant, app and secret", async () => {
    systemApi.listDeviceIntegrations.mockResolvedValue({ data: [] });
    systemApi.createDeviceIntegration.mockResolvedValue({ data: { ...INTUNE, id: 3 } });
    renderIt();
    await userEvent.selectOptions(await screen.findByLabelText("Tipo"), "intune");
    await userEvent.type(screen.getByLabelText("Nombre"), "Intune prod");
    await userEvent.type(screen.getByLabelText("Tenant ID"), "tenant-1");
    await userEvent.type(screen.getByLabelText("Client ID"), "app-1");
    await userEvent.type(screen.getByLabelText("Client secret"), "s3cret");
    await userEvent.click(screen.getByRole("button", { name: "Agregar integración" }));
    expect(systemApi.createDeviceIntegration).toHaveBeenCalledWith({
      provider: "intune", name: "Intune prod", config: { tenant_id: "tenant-1", client_id: "app-1" }, secret: "s3cret" });
  });

  it("shows a webhook's token once, with the URL to post to", async () => {
    systemApi.listDeviceIntegrations.mockResolvedValue({ data: [] });
    systemApi.createDeviceIntegration.mockResolvedValue({ data: {
      ...INTUNE, id: 4, provider: "webhook", name: "Jamf", config: {}, has_secret: false, token: "nlc_abc" } });
    renderIt();
    await userEvent.selectOptions(await screen.findByLabelText("Tipo"), "webhook");
    await userEvent.type(screen.getByLabelText("Nombre"), "Jamf");
    expect(screen.queryByLabelText("Client secret")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Agregar integración" }));
    expect(systemApi.createDeviceIntegration).toHaveBeenCalledWith({ provider: "webhook", name: "Jamf", config: {} });
    expect(await screen.findByText("nlc_abc")).toBeInTheDocument();
    expect(screen.getByText(/\/api\/v1\/device-compliance/)).toBeInTheDocument();
  });

  it("edits an integration: a new secret without re-creating it", async () => {
    systemApi.updateDeviceIntegration.mockResolvedValue({ data: INTUNE });
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Intune" }));
    expect(screen.getByLabelText("Tenant ID")).toHaveValue("t");
    await userEvent.type(screen.getByLabelText("Client secret"), "nuevo");
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(systemApi.updateDeviceIntegration).toHaveBeenCalledWith(1, {
      name: "Intune", config: { tenant_id: "t", client_id: "c" }, secret: "nuevo" });
  });

  it("keeps the secret when it is left empty", async () => {
    systemApi.updateDeviceIntegration.mockResolvedValue({ data: INTUNE });
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Intune" }));
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(systemApi.updateDeviceIntegration).toHaveBeenCalledWith(1, {
      name: "Intune", config: { tenant_id: "t", client_id: "c" } });
  });

  it("asks before replacing a webhook's token", async () => {
    systemApi.listDeviceIntegrations.mockResolvedValue({ data: [{ ...INTUNE, provider: "webhook", name: "Jamf", config: {} }] });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Nuevo token para Jamf" }));
    expect(confirm).toHaveBeenCalled();
    expect(systemApi.rotateDeviceIntegrationToken).not.toHaveBeenCalled();
    confirm.mockRestore();
  });

  it("shows the server's reason when adding fails", async () => {
    systemApi.listDeviceIntegrations.mockResolvedValue({ data: [] });
    systemApi.createDeviceIntegration.mockRejectedValue({ response: { data: { detail: "La URL tiene que ser https://" } } });
    renderIt();
    await userEvent.selectOptions(await screen.findByLabelText("Tipo"), "sentinelone");
    await userEvent.type(screen.getByLabelText("Nombre"), "S1");
    await userEvent.type(screen.getByLabelText("URL de la API"), "http://x");
    await userEvent.type(screen.getByLabelText("API token"), "t");
    await userEvent.click(screen.getByRole("button", { name: "Agregar integración" }));
    expect(await screen.findByText(/La URL tiene que ser https:\/\//)).toBeInTheDocument();
  });
});
