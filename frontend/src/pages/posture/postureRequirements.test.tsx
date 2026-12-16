import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PostureCheck } from "@/api/posture-checks";
import { setLanguage } from "@/i18n";
import { COUNTRY_CODES } from "@/lib/countries";
import { DeviceDetail } from "@/pages/devices/DeviceDetail";
import type { Peer } from "@/types/peer";
import { GeoIpStatus } from "./GeoIpStatus";
import { PostureChecks } from "./PostureChecks";
import { isCidr } from "./RequirementFields";

const api = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), geoip: vi.fn() }));
vi.mock("@/api/posture-checks", () => ({ postureChecksApi: api }));

const NOW = Date.UTC(2026, 11, 16, 12, 0, 0);

const OFICINA: PostureCheck = {
  id: 1, org_id: 1, name: "Oficina", description: null, min_os: {}, disk_encryption: false, antivirus: false,
  firewall: false, managed: false, rule_count: 1, failing_devices: 0,
  location: { action: "allow", countries: ["AR", "UY"] },
  network: { public: { action: "deny", cidrs: ["8.8.8.0/24"] }, local: null },
  processes: { windows: ["C:\\EDR\\agent.exe"], linux: ["falcon-sensor"] },
};

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

beforeEach(() => {
  act(() => setLanguage("es"));
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ data: [OFICINA] });
  api.create.mockResolvedValue({ data: OFICINA });
  api.update.mockResolvedValue({ data: OFICINA });
});

describe("Postura por ubicación, red y proceso", () => {
  it("summarizes the new requirements in the list", async () => {
    wrap(<PostureChecks />);
    const row = (await screen.findByRole("rowheader", { name: "Oficina" })).closest("tr")!;
    expect(within(row).getByText("Solo desde AR, UY · IP pública fuera de 1 rango · 2 procesos")).toBeInTheDocument();
  });

  it("creates a check with a country, ranges and processes", async () => {
    wrap(<PostureChecks />);
    await userEvent.click(await screen.findByRole("button", { name: "Nuevo check de postura" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Nombre"), "Producción");
    // Location: block a country picked by its name.
    const location = within(dialog).getByRole("radiogroup", { name: "Ubicación" });
    await userEvent.click(within(location).getByRole("radio", { name: "Bloquear estos países" }));
    await userEvent.selectOptions(within(dialog).getByLabelText("Agregar país"), "Argentina (AR)");
    expect(within(dialog).getByRole("button", { name: "Quitar Argentina (AR)" })).toBeInTheDocument();
    // Network: an invalid range is refused, a valid one becomes a chip.
    const local = within(dialog).getByLabelText("Rangos de Redes locales");
    await userEvent.type(local, "192.168.1.300/24{Enter}");
    expect(within(dialog).getByText("«192.168.1.300/24» no es un rango válido (por ejemplo 192.168.1.0/24)")).toBeInTheDocument();
    await userEvent.clear(local);
    await userEvent.type(local, "10.20.0.0/16");
    await userEvent.click(within(dialog).getByRole("button", { name: "Agregar a Rangos de Redes locales" }));
    expect(within(dialog).getByRole("button", { name: "Quitar 10.20.0.0/16" })).toBeInTheDocument();
    // Processes: Windows only.
    await userEvent.type(within(dialog).getByLabelText("Procesos de Windows"), "agent.exe{Enter}");
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.create).toHaveBeenCalledWith({
      name: "Producción", description: null, min_os: {}, disk_encryption: false, antivirus: false, firewall: false,
      managed: false, location: { action: "deny", countries: ["AR"] },
      network: { public: null, local: { action: "allow", cidrs: ["10.20.0.0/16"] } },
      processes: { windows: ["agent.exe"] },
    });
  });

  it("removing every country, range and process sends no requirement", async () => {
    wrap(<PostureChecks />);
    await userEvent.click(await screen.findByRole("button", { name: "Editar Oficina" }));
    const dialog = await screen.findByRole("dialog");
    for (const name of ["Quitar Argentina (AR)", "Quitar Uruguay (UY)", "Quitar 8.8.8.0/24",
      "Quitar C:\\EDR\\agent.exe", "Quitar falcon-sensor"]) {
      await userEvent.click(within(dialog).getByRole("button", { name }));
    }
    await userEvent.click(within(dialog).getByRole("button", { name: "Guardar" }));
    expect(api.update).toHaveBeenCalledWith(1, expect.objectContaining({ location: null, network: null, processes: {} }));
  });

  it("shows the GeoIP database status", async () => {
    api.geoip.mockResolvedValue({ data: { loaded: true, path: "/data/geoip-country.mmdb", database_type: "GeoLite2-Country",
      build_date: "2026-12-10", error: null } });
    wrap(<GeoIpStatus />);
    expect(await screen.findByText("Cargada: GeoLite2-Country, compilada el 2026-12-10.")).toBeInTheDocument();
  });

  it("explains how to load a GeoIP database when there is none", async () => {
    api.geoip.mockResolvedValue({ data: { loaded: false, path: "/data/geoip-country.mmdb", database_type: null,
      build_date: null, error: null } });
    wrap(<GeoIpStatus />);
    expect(await screen.findByText(/ningún equipo cumple los checks con ubicación/)).toBeInTheDocument();
    expect(screen.getByText(/en \/data\/geoip-country\.mmdb, o indicá otra ruta con NETLOOM_GEOIP_DB_PATH/)).toBeInTheDocument();
  });

  it("tells an organization admin to ask for one", async () => {
    api.geoip.mockResolvedValue({ data: { loaded: false, path: null, database_type: null, build_date: null, error: "error" } });
    wrap(<GeoIpStatus />);
    expect(await screen.findByText("Pedile a quien administra el servidor que cargue una.")).toBeInTheDocument();
    expect(screen.getByText(/no se pudo abrir/)).toBeInTheDocument();
  });

  it("validates ranges", () => {
    for (const ok of ["10.0.0.0/8", "192.168.1.7", "0.0.0.0/0", "2001:db8::/32", "fe80::1"]) expect(isCidr(ok), ok).toBe(true);
    for (const bad of ["10.0.0.0/33", "300.1.1.1", "10.0.0/8", "2001:db8::/129", "abc", "10.0.0.0/8/1", "10.0.0.0/"]) {
      expect(isCidr(bad), bad).toBe(false);
    }
  });

  it("knows every country code once", () => {
    expect(COUNTRY_CODES).toContain("XK");
    expect(COUNTRY_CODES).toHaveLength(250);
    expect(new Set(COUNTRY_CODES).size).toBe(250);
  });

  it("shows the device's public IP, where it came from and its country", () => {
    const peer = {
      id: 7, name: "ana-nb", description: null, peer_type: "roadwarrior", device_type: "laptop", os: "Windows",
      public_key: "k", assigned_ip: "100.169.0.10/32", network_id: null, tunnel_mode: "split", remote_subnets: [],
      dns: null, persistent_keepalive: 25, is_enabled: true, is_system: false, group_ids: [], created_at: "", updated_at: "",
      revoked_at: null, is_online: false, sync_status: "green", sync_message: "", config_revision: 1,
      applied_config_revision: 1, last_config_applied_at: null, last_config_downloaded_at: null,
      last_seen_at: null, last_handshake: 0, owner: null, posture_status: "ok",
      posture_public_ip: "181.10.20.30", posture_public_ip_source: "wireguard", posture_country: "AR",
      posture_public_ip_at: new Date(NOW - 5 * 60_000).toISOString(), posture_public_ip_stale: true,
      posture_checks: [{ id: 1, name: "Oficina", status: "failing",
        failures: [{ check: "location", message: "Ubicación: sin dato (no hay base GeoIP cargada)" }] }],
    } as Peer;
    wrap(<DeviceDetail now={NOW} groups={[]} onAction={() => {}} peer={peer} />);
    const line = screen.getByText("IP pública:").closest("p")!;
    expect(line).toHaveTextContent("IP pública: 181.10.20.30 · WireGuard · Argentina (AR) · vista hace 5 min");
    expect(line).toHaveTextContent("Vista hace demasiado");
    expect(screen.getByText(/no hay base GeoIP cargada/)).toBeInTheDocument();
  });
});
