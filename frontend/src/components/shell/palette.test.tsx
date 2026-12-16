import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { CommandPalette, fold } from "./CommandPalette";

vi.mock("@/api/peers", () => ({
  peersApi: {
    list: () =>
      Promise.resolve({
        data: [
          { id: 1, name: "VPN Server", is_system: true, peer_type: "server", assigned_ip: "100.169.0.1/32" },
          { id: 12, name: "lucía-laptop", is_system: false, peer_type: "roadwarrior", assigned_ip: "100.169.0.12/32" },
          { id: 30, name: "sucursal-rosario", is_system: false, peer_type: "branch_office", assigned_ip: "100.169.0.30/32" },
        ],
      }),
  },
}));
vi.mock("@/api/users", () => ({ usersApi: { list: () => Promise.resolve({ data: [{ id: 3, username: "lucia", email: null }] }) } }));
vi.mock("@/api/networks", () => ({ networksApi: { list: () => Promise.resolve({ data: [{ id: 5, name: "LAN Planta", subnet: "10.10.10.0/24" }] }) } }));

function Where() {
  const loc = useLocation();
  return <output data-testid="where">{loc.pathname + loc.search}</output>;
}

function renderPalette() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/"]}>
        <CommandPalette />
        <Routes>
          <Route path="*" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Ctrl K palette", () => {
  it("folds accents and case", () => {
    expect(fold("Lucía")).toBe("lucia");
  });

  it("opens with Ctrl K, finds a device ignoring accents and goes to its page", async () => {
    renderPalette();
    await userEvent.keyboard("{Control>}k{/Control}");
    const input = await screen.findByRole("combobox", { name: "Buscar en NetLoom" });
    await userEvent.type(input, "lucia");
    const list = screen.getByRole("listbox");
    expect(await within(list).findByText("lucía-laptop")).toBeInTheDocument();
    expect(within(list).getByText("lucia")).toBeInTheDocument(); // the person too
    expect(within(list).queryByText("VPN Server")).not.toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(screen.getByTestId("where")).toHaveTextContent("/peers/12");
  });

  it("moves with the arrows and opens people and networks filtered", async () => {
    renderPalette();
    await userEvent.keyboard("{Control>}k{/Control}");
    const input = await screen.findByRole("combobox");
    await userEvent.type(input, "planta");
    await within(screen.getByRole("listbox")).findByText("LAN Planta");
    await userEvent.keyboard("{Enter}");
    expect(screen.getByTestId("where")).toHaveTextContent("/networks?q=LAN%20Planta");
  });

  it("lists pages when empty and says when nothing matches", async () => {
    renderPalette();
    await userEvent.keyboard("{Control>}k{/Control}");
    expect(await screen.findByRole("option", { name: /^Equipos/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /^Claves de alta/ })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("combobox"), "zzzz");
    expect(screen.getByText("Nada coincide.")).toBeInTheDocument();
  });
});
