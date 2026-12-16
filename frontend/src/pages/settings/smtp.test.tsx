import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { SmtpSettings } from "./SmtpSettings";

const smtpApi = vi.hoisted(() => ({ get: vi.fn(), update: vi.fn(), test: vi.fn() }));
vi.mock("@/api/smtp", () => ({ smtpApi }));

const SAVED = {
  host: "smtp.acme.test",
  port: 587,
  tls: "starttls",
  username: "netloom",
  has_password: true,
  from_address: "NetLoom <vpn@acme.test>",
  configured: true,
};

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SmtpSettings />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  act(() => setLanguage("es"));
  smtpApi.get.mockResolvedValue({ data: SAVED });
  smtpApi.update.mockImplementation((body) => Promise.resolve({ data: { ...SAVED, ...body } }));
});

describe("Email (SMTP)", () => {
  it("loads the saved settings without ever showing the password", async () => {
    renderIt();
    expect(await screen.findByDisplayValue("smtp.acme.test")).toBeInTheDocument();
    expect(screen.getByLabelText("Contraseña")).toHaveValue("");
    expect(screen.getByText(/Hay una contraseña guardada/)).toBeInTheDocument();
    expect(screen.getByText("Configurado: las invitaciones salen por email.")).toBeInTheDocument();
  });

  it("saves changes and keeps the password when the field is empty", async () => {
    renderIt();
    await screen.findByDisplayValue("smtp.acme.test");
    const port = screen.getByLabelText("Puerto");
    await userEvent.clear(port);
    await userEvent.type(port, "2525");
    await userEvent.type(screen.getByLabelText("URL pública del panel (opcional)"), "https://vpn.acme.test");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(smtpApi.update).toHaveBeenCalledWith({
      host: "smtp.acme.test", port: 2525, tls: "starttls", username: "netloom", from_address: "NetLoom <vpn@acme.test>",
      public_url: "https://vpn.acme.test",
    });
  });

  it("asks for the password again when the host or security changes", async () => {
    renderIt();
    const host = await screen.findByDisplayValue("smtp.acme.test");
    await userEvent.clear(host);
    await userEvent.type(host, "mail.acme.test");
    await userEvent.selectOptions(screen.getByLabelText("Seguridad"), "tls");
    expect(screen.getByLabelText("Puerto")).toHaveValue("465");
    expect(screen.getByText(/volvé a cargar la contraseña/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Guardar" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Contraseña"), "nueva");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(smtpApi.update).toHaveBeenCalledWith(expect.objectContaining({ host: "mail.acme.test", tls: "tls", password: "nueva" }));
  });

  it("sends a new password and can clear the saved one", async () => {
    renderIt();
    await screen.findByDisplayValue("smtp.acme.test");
    await userEvent.type(screen.getByLabelText("Contraseña"), "nueva");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(smtpApi.update).toHaveBeenLastCalledWith(expect.objectContaining({ password: "nueva" }));
    await userEvent.click(screen.getByRole("button", { name: "Borrar la contraseña guardada" }));
    expect(smtpApi.update).toHaveBeenLastCalledWith(expect.objectContaining({ password: "" }));
  });

  it("sends a test email and shows the server's error", async () => {
    smtpApi.test.mockRejectedValueOnce({ response: { status: 502, data: { detail: "Error SMTP: 554" } } });
    renderIt();
    await screen.findByDisplayValue("smtp.acme.test");
    await userEvent.type(screen.getByLabelText("Mandar una prueba a"), "me@acme.test");
    await userEvent.click(screen.getByRole("button", { name: "Enviar email de prueba" }));
    expect(smtpApi.test).toHaveBeenCalledWith("me@acme.test");
    expect(await screen.findByRole("alert")).toHaveTextContent("No salió: Error SMTP: 554");
    smtpApi.test.mockResolvedValueOnce({ data: { ok: true } });
    await userEvent.click(screen.getByRole("button", { name: "Enviar email de prueba" }));
    expect(await screen.findByText("Email de prueba enviado.")).toBeInTheDocument();
  });

  it("can't send a test before saving or without SMTP", async () => {
    smtpApi.get.mockResolvedValue({ data: { ...SAVED, host: null, configured: false, has_password: false } });
    renderIt();
    expect(await screen.findByText("Sin configurar: las invitaciones se comparten copiando el enlace.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Mandar una prueba a"), "me@acme.test");
    expect(screen.getByRole("button", { name: "Enviar email de prueba" })).toBeDisabled();
  });
});
