import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Checklist } from "@/api/alerts";
import { setLanguage } from "@/i18n";
import { CHECKLIST_DISMISS_KEY, SetupChecklist } from "./SetupChecklist";

const api = vi.hoisted(() => ({ list: vi.fn(), ack: vi.fn(), checklist: vi.fn() }));
vi.mock("@/api/alerts", async (orig) => ({ ...(await orig<typeof import("@/api/alerts")>()), alertsApi: api }));

const CHECKLIST: Checklist = {
  done: 2,
  total: 7,
  items: [
    { id: "server", done: true, link: "/system/server", optional: false },
    { id: "site", done: false, link: "/networks", optional: false },
    { id: "person", done: true, link: "/users", optional: false },
    { id: "device", done: false, link: "/peers", optional: false },
    { id: "policy", done: false, link: "/policies", optional: false },
    { id: "tls", done: false, link: "/system/server", optional: false },
    { id: "backup", done: false, link: "/system/backup", optional: false },
    { id: "mesh", done: false, link: "/system/server", optional: true },
  ],
};

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <SetupChecklist />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  api.checklist.mockReset();
  act(() => setLanguage("es"));
});

describe("Primeros pasos", () => {
  it("reflects the server state and links each step to where it is done", async () => {
    api.checklist.mockResolvedValue({ data: CHECKLIST });
    renderCard();
    const card = await screen.findByRole("region", { name: "Primeros pasos" });
    expect(within(card).getByText("2 de 7 listos", { selector: "p" })).toBeInTheDocument();

    const device = within(card).getByRole("link", { name: "Conectá un equipo — Ir" });
    expect(device).toHaveAttribute("href", "/peers");
    expect(device.closest("li")).toHaveAttribute("data-done", "false");

    const server = within(card).getByRole("link", { name: "Configurá el servidor (dirección pública) — Hecho" });
    expect(server).toHaveAttribute("href", "/system/server");
    expect(server.closest("li")).toHaveAttribute("data-done", "true");

    expect(within(card).getByRole("link", { name: /Hacé una copia de seguridad/ })).toHaveAttribute("href", "/system/backup");
    expect(within(card).getByRole("link", { name: /malla/ })).toHaveTextContent("Opcional");
  });

  it("congratulates when everything is done and can be dismissed for good", async () => {
    api.checklist.mockResolvedValue({ data: { ...CHECKLIST, done: 7 } });
    renderCard();
    expect(await screen.findByText("¡Listo! Ya configuraste lo básico.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ocultar" }));
    expect(screen.queryByRole("region", { name: "Primeros pasos" })).toBeNull();
    expect(localStorage.getItem(CHECKLIST_DISMISS_KEY)).toBe("1");
  });

  it("stays hidden (and does not even ask) once dismissed", () => {
    localStorage.setItem(CHECKLIST_DISMISS_KEY, "1");
    renderCard();
    expect(screen.queryByRole("region")).toBeNull();
    expect(api.checklist).not.toHaveBeenCalled();
  });
});
