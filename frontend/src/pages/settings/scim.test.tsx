import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ScimProvisioning } from "./ScimProvisioning";

const scimApi = vi.hoisted(() => ({
  listTokens: vi.fn(), createToken: vi.fn(), revokeToken: vi.fn(), listGroups: vi.fn(), linkGroup: vi.fn(),
}));
vi.mock("@/api/scim", () => ({ scimApi }));
vi.mock("@/api/organizations", () => ({
  organizationsApi: { list: () => Promise.resolve({ data: [{ id: 1, name: "Default", slug: "default", description: null }] }) },
}));

function renderIt() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><ScimProvisioning /></QueryClientProvider>);
}

beforeEach(() => {
  Object.values(scimApi).forEach((f) => f.mockReset());
  scimApi.listTokens.mockResolvedValue({ data: [
    { id: 1, name: "Entra", org_id: 1, org_name: "Default", prefix: "nls_abcd1234", created_at: "2026-12-15T10:00:00",
      last_used_at: null, revoked_at: null },
  ] });
  scimApi.listGroups.mockResolvedValue({ data: [
    { id: "g1", org_id: 1, org_name: "Default", display_name: "VPN-Planta", peer_group_id: null, members: 3,
      options: [{ id: 7, name: "Soporte" }] },
    { id: "g2", org_id: 2, org_name: "Otra", display_name: "Planta", peer_group_id: 9, members: 1,
      options: [{ id: 9, name: "Planta-2" }] },
  ] });
  scimApi.createToken.mockResolvedValue({ data: { id: 2, name: "Okta", prefix: "nls_zz", token: "nls_secret_once" } });
  scimApi.revokeToken.mockResolvedValue({});
  scimApi.linkGroup.mockResolvedValue({ data: {} });
});

describe("Aprovisionamiento SCIM", () => {
  it("shows the base URL and creates a token shown once", async () => {
    renderIt();
    expect(await screen.findByText(/\/api\/scim\/v2$/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Nombre del token SCIM"), "Okta");
    await userEvent.click(screen.getByRole("button", { name: "Crear token SCIM" }));
    expect(scimApi.createToken).toHaveBeenCalledWith({ name: "Okta", org_id: 1 });
    expect(await screen.findByText("nls_secret_once")).toBeInTheDocument();
  });

  it("revokes a token", async () => {
    renderIt();
    await userEvent.click(await screen.findByRole("button", { name: "Revocar el token Entra" }));
    expect(scimApi.revokeToken).toHaveBeenCalledWith(1);
  });

  it("links a pushed group to a NetLoom group of its organization", async () => {
    renderIt();
    const select = await screen.findByLabelText("Grupo de NetLoom para VPN-Planta");
    expect(within(select).queryByText("Planta-2")).toBeNull();
    // another organization's group shows its own link, not "unlinked" (review #3)
    expect(screen.getByLabelText("Grupo de NetLoom para Planta")).toHaveValue("9");
    expect(screen.getByText("Otra")).toBeInTheDocument();
    await userEvent.selectOptions(select, "7");
    expect(scimApi.linkGroup).toHaveBeenCalledWith("g1", 7);
  });
});
