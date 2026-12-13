import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { InternalAxiosRequestConfig } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";
import client from "@/api/client";
import { setLanguage } from "@/i18n";
import { ORG_STORAGE_KEY, canSeeSystemPages, isSuperadmin } from "@/lib/roles";
import { OrgSwitcher } from "./OrgSwitcher";
import { visibleSections } from "./nav";

const organizationsApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }));
vi.mock("@/api/organizations", async (orig) => ({
  ...(await orig<typeof import("@/api/organizations")>()),
  organizationsApi,
}));
const me = vi.hoisted(() => ({ user: {} as Record<string, unknown> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: me.user }) }));

const org = (id: number, name: string) => ({
  id, name, slug: name.toLowerCase(), description: null, created_at: "", updated_at: "", user_count: 0, peer_count: 0,
});

function renderSwitcher() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  render(
    <QueryClientProvider client={qc}>
      <OrgSwitcher />
    </QueryClientProvider>,
  );
  return { invalidate };
}

describe("OrgSwitcher", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    me.user = { username: "root", is_admin: true, role: "admin", is_superadmin: true };
    act(() => setLanguage("es"));
  });

  it("is hidden while only the Default organization exists", async () => {
    organizationsApi.list.mockResolvedValue({ data: [org(1, "Default")] });
    renderSwitcher();
    await waitFor(() => expect(organizationsApi.list).toHaveBeenCalled());
    expect(screen.queryByLabelText("Organización activa")).not.toBeInTheDocument();
  });

  it("is hidden (and never lists organizations) for an organization admin", () => {
    me.user = { username: "acme-admin", is_admin: true, role: "admin", is_superadmin: false };
    renderSwitcher();
    expect(organizationsApi.list).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("Organización activa")).not.toBeInTheDocument();
  });

  it("with two organizations, selecting one stores it, refetches and sends the header", async () => {
    organizationsApi.list.mockResolvedValue({ data: [org(1, "Default"), org(2, "Acme")] });
    const { invalidate } = renderSwitcher();
    const select = await screen.findByLabelText("Organización activa");
    expect(select).toHaveValue("");
    expect(screen.getByRole("option", { name: "Todas las organizaciones" })).toBeInTheDocument();

    await userEvent.selectOptions(select, "2");
    expect(localStorage.getItem(ORG_STORAGE_KEY)).toBe("2");
    expect(invalidate).toHaveBeenCalled();

    const seen: Record<string, unknown>[] = [];
    const adapter = (config: InternalAxiosRequestConfig) => {
      seen.push({ ...config.headers });
      return Promise.resolve({ data: null, status: 200, statusText: "OK", headers: {}, config });
    };
    await client.get("/peers", { adapter });
    expect(seen[0]["X-Netloom-Org"]).toBe("2");

    await userEvent.selectOptions(select, "");
    expect(localStorage.getItem(ORG_STORAGE_KEY)).toBeNull();
    await client.get("/peers", { adapter });
    expect(seen[1]["X-Netloom-Org"]).toBeUndefined();
  });
});

describe("system navigation", () => {
  it("organization admins don't get the global system pages", () => {
    const orgAdmin = { role: "admin", is_admin: true, is_superadmin: false };
    expect(canSeeSystemPages(orgAdmin)).toBe(false);
    const settings = visibleSections({ system: false, superadmin: false }).find((s) => s.id === "settings")!;
    expect(settings.routes.map((r) => r.path)).toEqual(["/system/tokens"]);
  });

  it("servers without organizations keep every page (no is_superadmin field)", () => {
    const legacy = { role: "admin", is_admin: true };
    expect(canSeeSystemPages(legacy)).toBe(true);
    expect(isSuperadmin(legacy)).toBe(false);
    const settings = visibleSections({ system: true, superadmin: false }).find((s) => s.id === "settings")!;
    expect(settings.routes.map((r) => r.path)).not.toContain("/system/organizations");
    expect(settings.routes.map((r) => r.path)).toContain("/system/server");
  });

  it("a superadmin also sees Organizations", () => {
    const settings = visibleSections({ system: true, superadmin: true }).find((s) => s.id === "settings")!;
    expect(settings.routes.map((r) => r.path)).toContain("/system/organizations");
  });
});
