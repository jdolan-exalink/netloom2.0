import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { setLanguage } from "@/i18n";
import type { Peer } from "@/types/peer";
import { DeviceDetail } from "./DeviceDetail";

const PEER = {
  id: 7, name: "ana-nb", description: null, peer_type: "roadwarrior", device_type: "laptop", os: "Windows",
  public_key: "k", assigned_ip: "100.169.0.10/32", network_id: null, tunnel_mode: "split", remote_subnets: [],
  dns: null, persistent_keepalive: 25, is_enabled: true, is_system: false, group_ids: [], created_at: "", updated_at: "",
  revoked_at: null, is_online: false, sync_status: "green", sync_message: "", config_revision: 1,
  applied_config_revision: 1, last_config_applied_at: null, last_config_downloaded_at: null,
  last_seen_at: null, last_handshake: 0, owner: null, posture_status: "ok",
} as Peer;

beforeEach(() => act(() => setLanguage("es")));

describe("MDM/EDR in the device detail", () => {
  it("lists what each integration says", () => {
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <DeviceDetail now={Date.now()} groups={[]} onAction={() => {}} peer={{ ...PEER, posture_mdm: [
            { integration: "Intune", provider: "intune", compliant: true, detail: "compliant", matched_by: "serial", seen_at: "2026-12-15T11:45:00Z" },
            { integration: "Falcon", provider: "crowdstrike", compliant: false, detail: "contained", matched_by: "hostname", seen_at: "2026-12-15T11:45:00Z" },
          ] }} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/Intune: cumple/)).toBeInTheDocument();
    expect(screen.getByText(/Falcon: no cumple \(contained\)/)).toBeInTheDocument();
    expect(screen.getByText(/por nombre/)).toBeInTheDocument();
  });
});
