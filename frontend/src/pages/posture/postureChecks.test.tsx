import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PostureCheck } from "@/api/posture-checks";
import { PostureChecks } from "./PostureChecks";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }));
vi.mock("@/api/posture-checks", () => ({ postureChecksApi: api }));

const PROD: PostureCheck = {
  id: 1, org_id: 1, name: "Producción", description: "Servidores de producción", min_os: { windows: "10.0.19045" },
  disk_encryption: true, antivirus: false, firewall: true, managed: false, rule_count: 2, failing_devices: 3,
  location: null, network: null, processes: {},
};
const WIKI: PostureCheck = { ...PROD, id: 2, name: "Wiki", description: null, min_os: {}, disk_encryption: false,
  firewall: false, rule_count: 0, failing_devices: 0 };

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><PostureChecks /></QueryClientProvider>);
}

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: [PROD, WIKI] });
  api.create.mockResolvedValue({ data: PROD });
  api.update.mockResolvedValue({ data: PROD });
  api.remove.mockResolvedValue({ data: null });
});

describe("Checks por regla", () => {
  it("lists each check with its requirements, rules and failing devices", async () => {
    renderIt();
    const row = (await screen.findByRole("rowheader", { name: /Producción/ })).closest("tr")!;
    const cells = within(row);
    expect(cells.getByText("Disco cifrado · Firewall del sistema prendido · Windows ≥ 10.0.19045")).toBeInTheDocument();
    expect(cells.getByText("2 reglas")).toBeInTheDocument();
    expect(cells.getByText("3 equipos")).toBeInTheDocument();
    const wiki = within(screen.getByRole("rowheader", { name: "Wiki" }).closest("tr")!);
    expect(wiki.getByText("Sin requisitos")).toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    api.list.mockResolvedValue({ data: [] });
    renderIt();
    expect(await screen.findByText(/Todavía no hay checks de postura/)).toBeInTheDocument();
  });

  it("creates a check with the same fields as the global requirements", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Nuevo check de postura" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Nombre"), "Contabilidad");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "Antivirus prendido y actualizado" }));
    await userEvent.type(within(dialog).getByLabelText("Versión mínima de macOS"), "14.0");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.create).toHaveBeenCalledWith({
      name: "Contabilidad", description: null, min_os: { macos: "14.0" },
      disk_encryption: false, antivirus: true, firewall: false, managed: false,
      location: null, network: null, processes: {},
    });
  });

  it("edits a check", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Producción" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Nombre")).toHaveValue("Producción");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "Firewall del sistema prendido" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.update).toHaveBeenCalledWith(1, expect.objectContaining({ firewall: false, disk_encryption: true }));
  });

  it("says when the name is taken", async () => {
    api.create.mockRejectedValue({ response: { status: 409 } });
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Nuevo check de postura" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Nombre"), "Wiki");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Ya hay un check de postura con ese nombre");
  });

  it("asks before deleting and lists the rules that still use it", async () => {
    api.remove.mockRejectedValueOnce({ response: { status: 409, data: { detail: {
      message: "x", rules: [{ kind: "policy", id: 4, label: "Soporte → Ventas" }, { kind: "access", id: 9, label: "Soporte → Planta" }],
    } } } });
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Borrar Producción" }));
    const dialog = await screen.findByRole("dialog");
    expect(api.remove).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Borrar" }));
    expect(api.remove).toHaveBeenCalledWith(1, false);
    expect(await within(dialog).findByText("Regla Soporte → Ventas")).toBeInTheDocument();
    expect(within(dialog).getByText("Acceso Soporte → Planta")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Quitarlo de las reglas y borrar" }));
    expect(api.remove).toHaveBeenLastCalledWith(1, true);
  });
});
