import { describe, expect, it } from "vitest";
import i18n from "i18next";
import type { Peer } from "@/types/peer";
import { deviceState, formatAgo } from "./deviceState";

const NOW = Date.parse("2026-11-30T12:00:00Z");
const t = i18n.getFixedT("es");

function peer(p: Partial<Peer> = {}): Peer {
  return {
    id: 1, name: "lucia-laptop", description: null, peer_type: "roadwarrior", device_type: "laptop", os: "Windows",
    public_key: "k", assigned_ip: "100.169.0.14/32", network_id: null, tunnel_mode: "split", remote_subnets: [],
    dns: null, persistent_keepalive: 25, is_enabled: true, is_system: false, group_ids: [], created_at: "", updated_at: "",
    revoked_at: null, is_online: false, sync_status: "green", sync_message: "", config_revision: 1,
    applied_config_revision: 1, last_config_applied_at: null, last_config_downloaded_at: null,
    last_seen_at: null, last_handshake: 0, owner: null, ...p,
  };
}
const ago = (s: number) => new Date(NOW - s * 1000).toISOString();

describe("deviceState", () => {
  it("connected follows the last API contact (180 s)", () => {
    expect(deviceState(peer({ last_seen_at: ago(60) }), NOW).connected).toBe("yes");
    expect(deviceState(peer({ last_seen_at: ago(600) }), NOW).connected).toBe("no");
    expect(deviceState(peer(), NOW).connected).toBe("never");
  });

  it("connected does not apply to sites (no client app)", () => {
    expect(deviceState(peer({ peer_type: "branch_office" }), NOW).connected).toBe("na");
  });

  it("tunnel follows the WireGuard handshake", () => {
    expect(deviceState(peer({ is_online: true, last_handshake: NOW / 1000 - 30 }), NOW).tunnel).toBe("yes");
    expect(deviceState(peer({ is_online: false, last_handshake: NOW / 1000 - 9000 }), NOW).tunnel).toBe("no");
    const never = deviceState(peer(), NOW);
    expect(never.tunnel).toBe("never");
    expect(never.handshakeAgoS).toBeNull();
  });

  it("config maps sync_status", () => {
    expect(deviceState(peer({ sync_status: "green" }), NOW).config).toBe("applied");
    expect(deviceState(peer({ sync_status: "yellow" }), NOW).config).toBe("pending");
    expect(deviceState(peer({ sync_status: "red" }), NOW).config).toBe("pending");
  });
});

describe("formatAgo", () => {
  it("says Nunca for null and never a huge age", () => {
    expect(formatAgo(null, t)).toBe("Nunca");
  });
  it("uses the largest whole unit", () => {
    expect(formatAgo(45, t)).toBe("hace 45 s");
    expect(formatAgo(180, t)).toBe("hace 3 min");
    expect(formatAgo(7200, t)).toBe("hace 2 h");
    expect(formatAgo(4 * 86400, t)).toBe("hace 4 d");
  });
});
