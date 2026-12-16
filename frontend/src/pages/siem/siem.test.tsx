import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { SiemPage } from "./SiemPage";

const eventExportApi = vi.hoisted(() => ({
  list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), test: vi.fn(), status: vi.fn(),
}));
vi.mock("@/api/event-export", () => ({ eventExportApi }));
const orgs = vi.hoisted(() => ({ value: { orgs: [] as { id: number; name: string }[], multi: false, superadmin: true } }));
vi.mock("@/lib/useOrganizations", () => ({ useOrganizations: () => orgs.value }));

const STATUS = { last_success_at: "2026-12-16T12:00:00", last_error: null, last_error_at: null, queued: 3, failed: 0, dropped: 0 };
const WEBHOOK = {
  id: 1, name: "Datadog", kind: "webhook", enabled: true,
  config: { url: "https://http-intake.logs.datadoghq.com/…", header_name: "DD-API-KEY", format: "json" },
  has_header_value: true, has_hmac_secret: false, org_ids: null, action_prefixes: ["device."],
  connection_events: false, created_at: "2026-12-16T10:00:00", status: STATUS,
};
const SYSLOG = {
  id: 2, name: "Splunk", kind: "syslog", enabled: false,
  config: { host: "10.0.0.20", port: 6514, transport: "tls", format: "cef", facility: 13, ca_pem: null },
  has_header_value: false, has_hmac_secret: false, org_ids: [2], action_prefixes: null,
  connection_events: true, created_at: "2026-12-16T10:00:00",
  status: { ...STATUS, last_success_at: null, last_error: "HTTP 503", last_error_at: "2026-12-16T12:01:00", dropped: 5 },
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SiemPage />
    </QueryClientProvider>,
  );
}

const item = (name: string) => screen.getByRole("listitem", { name });

beforeEach(() => {
  vi.clearAllMocks();
  act(() => setLanguage("es"));
  orgs.value = { orgs: [], multi: false, superadmin: true };
  eventExportApi.list.mockResolvedValue({ data: [WEBHOOK, SYSLOG] });
  eventExportApi.create.mockResolvedValue({ data: WEBHOOK });
  eventExportApi.update.mockResolvedValue({ data: WEBHOOK });
  eventExportApi.remove.mockResolvedValue({});
});

describe("Exportar eventos (SIEM)", () => {
  it("lists destinations with their state, queue and last error", async () => {
    renderPage();
    expect(screen.getByRole("heading", { level: 1, name: "Exportar eventos (SIEM)" })).toBeInTheDocument();
    const dd = await screen.findByRole("listitem", { name: "Datadog" });
    expect(within(dd).getByText("Activo")).toBeInTheDocument();
    expect(within(dd).getByText(/3 en cola/)).toBeInTheDocument();
    expect(within(dd).getByText(WEBHOOK.config.url)).toBeInTheDocument();
    const splunk = item("Splunk");
    expect(within(splunk).getByText("Pausado")).toBeInTheDocument();
    expect(within(splunk).getByText(/Último error: HTTP 503/)).toBeInTheDocument();
    expect(within(splunk).getByText(/5 descartados por cola llena/)).toBeInTheDocument();
    expect(within(splunk).getByText("10.0.0.20:6514 (TLS)")).toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    eventExportApi.list.mockResolvedValue({ data: [] });
    renderPage();
    expect(await screen.findByText(/Todavía no hay destinos/)).toBeInTheDocument();
  });

  it("creates a webhook with its header, signature and filters", async () => {
    eventExportApi.list.mockResolvedValue({ data: [] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar destino" }));
    await userEvent.type(screen.getByLabelText("Nombre"), "Datadog");
    await userEvent.type(screen.getByLabelText("URL"), "https://intake.example.com/logs");
    await userEvent.selectOptions(screen.getByLabelText("Formato"), "ndjson");
    await userEvent.type(screen.getByLabelText("Encabezado de autenticación (opcional)"), "DD-API-KEY");
    await userEvent.type(screen.getByLabelText("Valor del encabezado"), "k3y");
    await userEvent.type(screen.getByLabelText("Secreto para firmar (HMAC-SHA256, opcional)"), "s3cret");
    await userEvent.type(screen.getByLabelText("Prefijos de acción (vacío: todas)"), "device., auth.");
    await userEvent.click(screen.getByRole("button", { name: "Agregar" }));
    expect(eventExportApi.create).toHaveBeenCalledWith({
      name: "Datadog", kind: "webhook", enabled: true,
      config: { url: "https://intake.example.com/logs", header_name: "DD-API-KEY", format: "ndjson" },
      header_value: "k3y", hmac_secret: "s3cret",
      org_ids: null, action_prefixes: ["device.", "auth."], connection_events: false,
    });
    await waitFor(() => expect(screen.queryByLabelText("URL")).toBeNull());
  });

  it("creates a syslog destination for some organizations", async () => {
    orgs.value = { orgs: [{ id: 1, name: "Default" }, { id: 2, name: "Acme" }], multi: true, superadmin: true };
    eventExportApi.list.mockResolvedValue({ data: [] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar destino" }));
    await userEvent.selectOptions(screen.getByLabelText("Tipo"), "syslog");
    expect(screen.queryByLabelText("URL")).toBeNull();
    await userEvent.type(screen.getByLabelText("Nombre"), "Splunk");
    await userEvent.type(screen.getByLabelText("Servidor"), "splunk.corp");
    await userEvent.clear(screen.getByLabelText("Puerto"));
    await userEvent.type(screen.getByLabelText("Puerto"), "6514");
    await userEvent.selectOptions(screen.getByLabelText("Transporte"), "tls");
    await userEvent.selectOptions(screen.getByLabelText("Formato"), "cef");
    await userEvent.type(screen.getByLabelText("CA propia (PEM, opcional)"), "-----BEGIN CERTIFICATE-----x");
    await userEvent.click(screen.getByLabelText("Todas las organizaciones"));
    await userEvent.click(screen.getByLabelText("Acme"));
    await userEvent.click(screen.getByLabelText(/Incluir eventos de conexión/));
    await userEvent.click(screen.getByRole("button", { name: "Agregar" }));
    expect(eventExportApi.create).toHaveBeenCalledWith({
      name: "Splunk", kind: "syslog", enabled: true,
      config: { host: "splunk.corp", port: 6514, transport: "tls", format: "cef", facility: 13, ca_pem: "-----BEGIN CERTIFICATE-----x" },
      org_ids: [2], action_prefixes: null, connection_events: true,
    });
  });

  it("edits without sending saved secrets unless they are typed or cleared", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Datadog" }));
    expect(screen.getByLabelText("Tipo")).toBeDisabled();
    expect(screen.getByLabelText("Valor del encabezado")).toHaveValue("");
    expect(screen.getByLabelText("Valor del encabezado")).toHaveAttribute("placeholder", "Guardado: dejalo vacío para conservarlo");
    // The URL is write-only: empty, with the masked one as a hint, and not required.
    expect(screen.getByLabelText("URL")).toHaveValue("");
    expect(screen.getByLabelText("URL")).not.toBeRequired();
    expect(screen.getByLabelText("URL")).toHaveAttribute("placeholder", expect.stringContaining("https://http-intake.logs.datadoghq.com/…"));
    await userEvent.clear(screen.getByLabelText("Nombre"));
    await userEvent.type(screen.getByLabelText("Nombre"), "DD");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(eventExportApi.update).toHaveBeenCalledWith(1, {
      name: "DD", enabled: true, config: { header_name: "DD-API-KEY", format: "json" },
      org_ids: null, action_prefixes: ["device."], connection_events: false,
    });
    await userEvent.click(await screen.findByRole("button", { name: "Editar Datadog" }));
    await userEvent.click(screen.getByLabelText("Borrar el valor guardado"));
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(eventExportApi.update).toHaveBeenLastCalledWith(1, expect.objectContaining({ header_value: "" }));
  });

  it("shows the server's reason when saving fails", async () => {
    eventExportApi.create.mockRejectedValue({ response: { data: { detail: "La URL tiene que ser https://host/…" } } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar destino" }));
    await userEvent.type(screen.getByLabelText("Nombre"), "x");
    await userEvent.type(screen.getByLabelText("URL"), "https://x.example");
    await userEvent.click(screen.getByRole("button", { name: "Agregar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("La URL tiene que ser https://host/…");
  });

  it("tests a destination and shows the result", async () => {
    eventExportApi.test.mockResolvedValueOnce({ data: { ok: true, error: null } })
      .mockResolvedValueOnce({ data: { ok: false, error: "HTTP 403" } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Probar Datadog" }));
    expect(await within(item("Datadog")).findByRole("status")).toHaveTextContent("Evento de prueba enviado.");
    await userEvent.click(screen.getByRole("button", { name: "Probar Datadog" }));
    expect(await within(item("Datadog")).findByText("No llegó: HTTP 403")).toBeInTheDocument();
    expect(eventExportApi.test).toHaveBeenCalledWith(1);
  });

  it("pauses and resumes", async () => {
    renderPage();
    await userEvent.click(await within(await screen.findByRole("listitem", { name: "Datadog" })).findByRole("button", { name: "Pausar" }));
    expect(eventExportApi.update).toHaveBeenCalledWith(1, { enabled: false });
    await userEvent.click(within(item("Splunk")).getByRole("button", { name: "Activar" }));
    expect(eventExportApi.update).toHaveBeenCalledWith(2, { enabled: true });
  });

  it("asks before deleting", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Borrar Datadog" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("¿Borrar Datadog?")).toBeInTheDocument();
    expect(within(dialog).getByText(/se pierden los 3 que estaban en cola/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancelar" }));
    expect(eventExportApi.remove).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Borrar Datadog" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Borrar" }));
    await waitFor(() => expect(eventExportApi.remove).toHaveBeenCalledWith(1));
  });

  it("sends a retyped URL", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Datadog" }));
    await userEvent.type(screen.getByLabelText("URL"), "https://new.example.com/logs");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(eventExportApi.update).toHaveBeenCalledWith(1, expect.objectContaining({
      config: { url: "https://new.example.com/logs", header_name: "DD-API-KEY", format: "json" },
    }));
  });

  it("warns that clearing the header name drops the saved value", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Datadog" }));
    expect(screen.queryByText(/el valor guardado se va a borrar/)).toBeNull();
    await userEvent.clear(screen.getByLabelText("Encabezado de autenticación (opcional)"));
    expect(screen.getByText(/el valor guardado se va a borrar/)).toBeInTheDocument();
  });

  it("won't save with no organization picked", async () => {
    orgs.value = { orgs: [{ id: 1, name: "Default" }, { id: 2, name: "Acme" }], multi: true, superadmin: true };
    eventExportApi.list.mockResolvedValue({ data: [] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Agregar destino" }));
    await userEvent.type(screen.getByLabelText("Nombre"), "x");
    await userEvent.type(screen.getByLabelText("URL"), "https://x.example");
    await userEvent.click(screen.getByLabelText("Todas las organizaciones"));
    expect(screen.getByRole("alert")).toHaveTextContent("Elegí al menos una organización");
    expect(screen.getByRole("button", { name: "Agregar" })).toBeDisabled();
    await userEvent.click(screen.getByLabelText("Acme"));
    expect(screen.queryByRole("alert")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Agregar" }));
    expect(eventExportApi.create).toHaveBeenCalledWith(expect.objectContaining({ org_ids: [2] }));
  });
});
