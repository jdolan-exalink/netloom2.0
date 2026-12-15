import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguage } from "@/i18n";
import { EnrollDialog } from "@/pages/devices/EnrollDialog";
import { OrganizationsPage } from "@/pages/settings/OrganizationsPage";
import { MoveOrgButton } from "./MoveOrgButton";

const me = vi.hoisted(() => ({ user: { id: 1, role: "admin", is_admin: true, is_superadmin: true } as Record<string, unknown> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: me.user }) }));

const organizationsApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() }));
vi.mock("@/api/organizations", async (orig) => ({
  ...(await orig<typeof import("@/api/organizations")>()),
  organizationsApi,
}));
const usersApi = vi.hoisted(() => ({ moveOrg: vi.fn() }));
vi.mock("@/api/users", async (orig) => ({ ...(await orig<typeof import("@/api/users")>()), usersApi }));
const peersApi = vi.hoisted(() => ({ moveOrg: vi.fn() }));
vi.mock("@/api/peers", async (orig) => ({ ...(await orig<typeof import("@/api/peers")>()), peersApi }));
const enrollmentApi = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn(), installInfo: vi.fn() }));
vi.mock("@/api/enrollment", async (orig) => ({ ...(await orig<typeof import("@/api/enrollment")>()), enrollmentApi }));
vi.mock("@/api/networks", () => ({ groupsApi: { list: () => Promise.resolve({ data: [] }) } }));
vi.mock("@/api/overlays", () => ({
  overlaysApi: {
    list: () =>
      Promise.resolve({
        data: {
          default: { subnet: "100.169.0.0/16" },
          overlays: [
            { id: 7, name: "beta-net", subnet: "10.70.0.0/24", enabled: true },
            { id: 8, name: "off-net", subnet: "10.71.0.0/24", enabled: false },
          ],
        },
      }),
  },
}));

const org = (id: number, name: string, email_domains: string | null = null) => ({
  id, name, slug: name.toLowerCase(), description: null, email_domains, created_at: "", updated_at: "", user_count: 0, peer_count: 0,
});
const ORGS = [org(1, "Default"), org(2, "Acme", "acme.com,acme.io"), org(3, "Beta")];

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  me.user = { id: 1, role: "admin", is_admin: true, is_superadmin: true };
  organizationsApi.list.mockResolvedValue({ data: ORGS });
  enrollmentApi.list.mockResolvedValue({ data: [] });
  enrollmentApi.installInfo.mockResolvedValue({ data: { client_api_url: null, cert_sha256: null, spki_pin: null } });
  act(() => setLanguage("es"));
});

describe("MoveOrgButton", () => {
  it("moves a person to the chosen organization after confirming", async () => {
    usersApi.moveOrg.mockResolvedValue({ data: {} });
    wrap(<MoveOrgButton kind="user" id={9} name="ana" orgId={1} />);
    await userEvent.click(await screen.findByRole("button", { name: "Mover a organización" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/todos sus equipos/)).toBeInTheDocument();
    const select = within(dialog).getByLabelText("Organización de destino");
    expect(within(select).queryByText("Default")).toBeNull(); // the current one is not offered
    await userEvent.selectOptions(select, "3");
    await userEvent.click(within(dialog).getByRole("button", { name: "Mover a Beta" }));
    expect(usersApi.moveOrg).toHaveBeenCalledWith(9, 3);
  });

  it("shows the server's 409 reason for a device", async () => {
    peersApi.moveOrg.mockRejectedValue({ response: { status: 409, data: { detail: "«laptop» está en la red VPN x" } } });
    wrap(<MoveOrgButton kind="peer" id={4} name="laptop" orgId={2} />);
    await userEvent.click(await screen.findByRole("button", { name: "Mover a organización" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Mover a Default" }));
    expect(peersApi.moveOrg).toHaveBeenCalledWith(4, 1);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("está en la red VPN x");
  });

  it("is hidden for organization admins, non-admin roles and single-org installs", async () => {
    me.user = { id: 1, role: "admin", is_admin: true, is_superadmin: false };
    const { unmount } = wrap(<MoveOrgButton kind="user" id={9} name="ana" orgId={1} />);
    expect(screen.queryByRole("button", { name: "Mover a organización" })).toBeNull();
    unmount();

    me.user = { id: 1, role: "operator", is_admin: true, is_superadmin: true };
    const second = wrap(<MoveOrgButton kind="user" id={9} name="ana" orgId={1} />);
    await act(async () => {});
    expect(screen.queryByRole("button", { name: "Mover a organización" })).toBeNull();
    second.unmount();

    me.user = { id: 1, role: "admin", is_admin: true, is_superadmin: true };
    organizationsApi.list.mockResolvedValue({ data: [ORGS[0]] });
    wrap(<MoveOrgButton kind="user" id={9} name="ana" orgId={1} />);
    await act(async () => {});
    expect(screen.queryByRole("button", { name: "Mover a organización" })).toBeNull();
  });
});

describe("Organization email domains", () => {
  it("shows and saves the SSO email domains", async () => {
    organizationsApi.update.mockResolvedValue({ data: ORGS[1] });
    wrap(<OrganizationsPage />);
    expect(await screen.findByText("Dominios SSO: acme.com, acme.io")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Editar Acme" }));
    const dialog = await screen.findByRole("dialog");
    const input = within(dialog).getByLabelText(/Dominios de email/);
    expect(input).toHaveValue("acme.com,acme.io");
    await userEvent.clear(input);
    await userEvent.type(input, "acme.com, acme.net");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(organizationsApi.update).toHaveBeenCalledWith(2, expect.objectContaining({ email_domains: "acme.com, acme.net" }));
  });
});

describe("Enrollment key VPN network", () => {
  it("offers the enabled overlays and sends the chosen one", async () => {
    enrollmentApi.create.mockResolvedValue({ data: { key: "nlek_x", name: "web" } });
    wrap(<EnrollDialog open onClose={() => {}} />);
    const select = await screen.findByLabelText("Red VPN");
    expect(within(select).getByText("Principal (100.169.0.0/16)")).toBeInTheDocument();
    expect(within(select).queryByText(/off-net/)).toBeNull();
    await userEvent.selectOptions(select, "7");
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "web");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(enrollmentApi.create).toHaveBeenCalledWith(expect.objectContaining({ name: "web", overlay_id: 7 }));
  });

  it("defaults to the main network and lists the key's network", async () => {
    enrollmentApi.list.mockResolvedValue({
      data: [{ id: 1, name: "srv", key_prefix: "nlek_ab", reusable: true, max_uses: null, uses: 0, group_ids: [],
               tunnel_mode: "split", device_type: "server", expires_at: null, revoked_at: null, last_used_at: null,
               created_at: "", status: "active", overlay_id: 7, overlay_name: "beta-net" }],
    });
    enrollmentApi.create.mockResolvedValue({ data: { key: "nlek_y", name: "db" } });
    wrap(<EnrollDialog open onClose={() => {}} />);
    expect(await screen.findByText(/red beta-net/)).toBeInTheDocument();
    await screen.findByLabelText("Red VPN");
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "db");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(enrollmentApi.create).toHaveBeenCalledWith(expect.objectContaining({ name: "db", overlay_id: null }));
  });
});

describe("Enrollment key approval", () => {
  it("preapproves by default and can require approval", async () => {
    enrollmentApi.create.mockResolvedValue({ data: { key: "nlek_z", name: "srv" } });
    wrap(<EnrollDialog open onClose={() => {}} />);
    const box = await screen.findByRole("checkbox", { name: /Preaprobado/ });
    expect(box).toBeChecked();
    await userEvent.click(box);
    await userEvent.type(screen.getByLabelText("Nombre de la clave"), "srv");
    await userEvent.click(screen.getByRole("button", { name: "Generar clave" }));
    expect(enrollmentApi.create).toHaveBeenCalledWith(expect.objectContaining({ name: "srv", preapproved: false }));
  });
});
