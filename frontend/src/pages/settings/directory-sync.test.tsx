import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DirectorySync } from "./DirectorySync";

const systemApi = vi.hoisted(() => ({ getDirectorySync: vi.fn(), updateDirectorySync: vi.fn(), runDirectorySync: vi.fn() }));
vi.mock("@/api/system", () => ({ systemApi }));

const BASE = { enabled: false, interval_minutes: 60, last_at: null, last_result: null };

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><DirectorySync /></QueryClientProvider>);
}

beforeEach(() => {
  Object.values(systemApi).forEach((f) => f.mockReset());
  systemApi.getDirectorySync.mockResolvedValue({ data: BASE });
  systemApi.updateDirectorySync.mockImplementation((b: object) => Promise.resolve({ data: { ...BASE, ...b } }));
  systemApi.runDirectorySync.mockResolvedValue({
    data: { at: "2026-12-15T12:00:00", created: 2, updated: 1, disabled: 1, enabled: 0, error: null },
  });
});

describe("Sincronización con el directorio", () => {
  it("turns it on with an interval", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("switch", { name: "Sincronizar con Active Directory" }));
    expect(systemApi.updateDirectorySync).toHaveBeenCalledWith({ enabled: true });
    const every = screen.getByLabelText("Cada cuántos minutos");
    await userEvent.clear(every);
    await userEvent.type(every, "30");
    await userEvent.click(screen.getByRole("button", { name: "Guardar intervalo" }));
    expect(systemApi.updateDirectorySync).toHaveBeenLastCalledWith({ interval_minutes: 30 });
  });

  it("syncs now and shows the summary", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Sincronizar ahora" }));
    expect(systemApi.runDirectorySync).toHaveBeenCalled();
    expect(await screen.findByText(/2 creadas · 1 con grupos actualizados · 1 desactivadas · 0 reactivadas/)).toBeInTheDocument();
  });

  it("shows the last error", async () => {
    systemApi.getDirectorySync.mockResolvedValue({
      data: { ...BASE, enabled: true, last_at: "2026-12-15T12:00:00",
              last_result: { at: "2026-12-15T12:00:00", created: 0, updated: 0, disabled: 0, enabled: 0,
                             error: "Se desactivarían 9 de 10 personas de AD (más de la mitad): no se aplicó nada" } },
    });
    renderIt();
    expect(await screen.findByRole("alert")).toHaveTextContent(/más de la mitad/);
  });
});
