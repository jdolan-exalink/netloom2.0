import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { setLanguage } from "@/i18n";
import type { Peer } from "@/types/peer";
import { DeviceDetail } from "./DeviceDetail";

function peer(p: Partial<Peer>): Peer {
  return {
    id: 7, name: "ana-nb", description: null, peer_type: "roadwarrior", device_type: "laptop", os: "Windows",
    public_key: "k", assigned_ip: "100.169.0.10/32", network_id: null, tunnel_mode: "split", remote_subnets: [],
    dns: null, persistent_keepalive: 25, is_enabled: true, is_system: false, group_ids: [], created_at: "", updated_at: "",
    revoked_at: null, is_online: false, sync_status: "green", sync_message: "", config_revision: 1,
    applied_config_revision: 1, last_config_applied_at: null, last_config_downloaded_at: null,
    last_seen_at: null, last_handshake: 0, owner: null, client_version: "2.2.0", ...p,
  };
}

function show(p: Peer) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DeviceDetail peer={p} groups={[]} now={Date.now()} onAction={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => act(() => setLanguage("es")));

describe("Protección post-cuántica", () => {
  it("says yes when the hub tunnel uses a preshared key", () => {
    show(peer({ pq_protected: true }));
    expect(screen.getByText("Protección post-cuántica")).toBeInTheDocument();
    expect(screen.getByText("Sí")).toBeInTheDocument();
  });

  it("says no for an app that does not support it yet", () => {
    show(peer({ pq_protected: false }));
    expect(screen.getByText("No")).toBeInTheDocument();
  });

  it("is not shown for routers and devices without the app", () => {
    show(peer({ client_version: null, peer_type: "branch_office" }));
    expect(screen.queryByText("Protección post-cuántica")).not.toBeInTheDocument();
  });
});
