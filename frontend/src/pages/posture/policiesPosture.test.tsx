import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Policy } from "@/types/network";
import { PoliciesPage } from "@/pages/PoliciesPage";

const RULE: Policy = {
  id: 4, org_id: 1, source_group_id: 1, source_group_name: "Soporte", dest_group_id: 2, dest_group_name: "Ventas",
  dest_ip_group_id: null, dest_ip_group_name: null, direction: "both", action: "allow", enabled: true,
  posture_check_ids: [5], position: 1, created_at: "", updated_at: "",
};

const policies = vi.hoisted(() => ({
  list: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), reorder: vi.fn(),
  firewallRules: vi.fn(), preview: vi.fn(), matrix: vi.fn(),
}));
vi.mock("@/api/networks", () => ({
  policiesApi: policies,
  groupsApi: { list: () => Promise.resolve({ data: [{ id: 1, name: "Soporte" }, { id: 2, name: "Ventas" }] }) },
  firewallApi: { getStatus: () => Promise.resolve({ data: { firewall_enabled: true } }), setStatus: vi.fn() },
}));
vi.mock("@/api/ip-groups", () => ({ ipGroupsApi: { list: () => Promise.resolve({ data: [] }) } }));
vi.mock("@/api/posture-checks", () => ({
  postureChecksApi: {
    list: () => Promise.resolve({ data: [
      { id: 5, org_id: 1, name: "Firewall", description: null, min_os: {}, disk_encryption: false, antivirus: false,
        firewall: true, managed: false, rule_count: 1, failing_devices: 0 },
      { id: 6, org_id: 1, name: "Disco", description: null, min_os: {}, disk_encryption: true, antivirus: false,
        firewall: false, managed: false, rule_count: 0, failing_devices: 0 },
      { id: 7, org_id: 2, name: "Ajeno", description: null, min_os: {}, disk_encryption: true, antivirus: false,
        firewall: false, managed: false, rule_count: 0, failing_devices: 0 },
    ] }),
  },
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}><MemoryRouter><PoliciesPage /></MemoryRouter></QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Object.values(policies).forEach((f) => f.mockReset());
  policies.list.mockResolvedValue({ data: [RULE] });
  policies.firewallRules.mockResolvedValue({ data: [] });
  policies.preview.mockResolvedValue({ data: [] });
  policies.update.mockResolvedValue({ data: RULE });
});

describe("Postura requerida en las reglas", () => {
  it("shows and edits the posture a rule requires", async () => {
    renderPage();
    const button = await screen.findByRole("button", { name: "Postura requerida de la regla 1" });
    expect(await within(button).findByText("Firewall")).toBeInTheDocument();
    await userEvent.click(button);
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Disco" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Listo" }));
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(policies.update).toHaveBeenCalledWith(4, { action: "allow", enabled: true, posture_check_ids: [5, 6] });
  });

  it("a deny rule lets go of its checks", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Postura requerida de la regla 1" });
    await userEvent.click(screen.getByRole("button", { name: /Permitir/ }));
    expect(screen.queryByRole("button", { name: "Postura requerida de la regla 1" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(policies.update).toHaveBeenCalledWith(4, { action: "deny", enabled: true });
  });

  it("keeps the checks when a rule goes to deny and back to allow", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Postura requerida de la regla 1" });
    await userEvent.click(screen.getByRole("button", { name: /Permitir/ }));
    await userEvent.click(screen.getByRole("button", { name: /Denegar/ }));
    expect(await within(screen.getByRole("button", { name: "Postura requerida de la regla 1" })).findByText("Firewall")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(policies.update).toHaveBeenCalledWith(4, { action: "allow", enabled: true, posture_check_ids: [5] });
  });

  it("offers only the checks of the rule's organization", async () => {
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Postura requerida de la regla 1" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByRole("checkbox", { name: "Disco" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("checkbox", { name: "Ajeno" })).toBeNull();
  });
});
