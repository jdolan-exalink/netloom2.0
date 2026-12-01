import { describe, expect, it } from "vitest";
import type { Topology } from "@/types/topology";
import { buildGraph, layoutGraph } from "./topologyLayout";

function topo(): Topology {
  return {
    server: { endpoint: "vpn.example.test", address: "100.169.0.1/16", firewall_enabled: true },
    sites: [{ id: 30, name: "Sucursal Rosario", is_enabled: true, online: true, last_handshake: 1, network_ids: [1] }],
    networks: [
      { id: 1, name: "LAN Rosario", subnet: "192.168.10.0/24", site_id: 30 },
      { id: 2, name: "LAN Central", subnet: "10.1.1.0/24", site_id: null },
    ],
    devices: [
      { id: 11, name: "ana-laptop", owner: "ana", device_type: "laptop", assigned_ip: "100.169.0.11/32", is_enabled: true, online: true, last_handshake: 1, config_state: "applied", group_ids: [100], reach: [1] },
      { id: 12, name: "juan-nb", owner: "juan", device_type: "laptop", assigned_ip: "100.169.0.12/32", is_enabled: true, online: true, last_handshake: 1, config_state: "pending", group_ids: [100, 200], reach: [1, 2] },
      { id: 13, name: "viejo", owner: null, device_type: "laptop", assigned_ip: "100.169.0.13/32", is_enabled: false, online: false, last_handshake: 0, config_state: "applied", group_ids: [], reach: [] },
    ],
    groups: [
      { id: 100, name: "Soporte", device_ids: [11, 12], reach: [1, 2] },
      { id: 200, name: "Admin", device_ids: [12], reach: [1, 2] },
    ],
  };
}

const byId = <T extends { id: string }>(xs: T[], id: string) => xs.find((x) => x.id === id)!;

describe("buildGraph", () => {
  it("hangs a site LAN from its site and a gateway-less LAN from the server", () => {
    const g = buildGraph(topo(), { group: null });
    expect(g.edges.some((e) => e.source === "site-30" && e.target === "lan-1")).toBe(true);
    expect(g.edges.some((e) => e.source === "server" && e.target === "lan-2")).toBe(true);
    expect(g.edges.some((e) => e.source === "site-30" && e.target === "server")).toBe(true);
  });

  it("draws disabled devices as off, pending config as pending", () => {
    const g = buildGraph(topo(), { group: null });
    expect(byId(g.nodes, "dev-13").data.state).toBe("off");
    expect(byId(g.nodes, "dev-12").data.state).toBe("pending");
    expect(byId(g.nodes, "dev-11").data.state).toBe("up");
  });

  it("highlights a group's devices and what they reach, dims the rest", () => {
    const g = buildGraph(topo(), { group: 200 });
    expect(byId(g.nodes, "dev-12").data.highlight).toBe(true);
    expect(byId(g.nodes, "dev-11").data.dim).toBe(true);
    expect(byId(g.nodes, "lan-2").data.highlight).toBe(true);
    expect(byId(g.nodes, "site-30").data.highlight).toBe(true);
  });

  it("highlights a device in several groups for any of them", () => {
    expect(byId(buildGraph(topo(), { group: 100 }).nodes, "dev-12").data.highlight).toBe(true);
    expect(byId(buildGraph(topo(), { group: 200 }).nodes, "dev-12").data.highlight).toBe(true);
  });

  it("collapses devices into one node per group above the threshold", () => {
    const g = buildGraph(topo(), { group: null, collapseOver: 2 });
    expect(g.nodes.filter((n) => n.type === "device")).toHaveLength(0);
    expect(g.nodes.map((n) => n.id)).toEqual(expect.arrayContaining(["grp-100", "grp-200", "grp-none"]));
  });
});

describe("layoutGraph", () => {
  it("places every node with sites left of the server and devices right of it", async () => {
    const g = await layoutGraph(buildGraph(topo(), { group: null }));
    for (const n of g.nodes) {
      expect(Number.isFinite(n.position.x)).toBe(true);
      expect(Number.isFinite(n.position.y)).toBe(true);
    }
    const x = (id: string) => byId(g.nodes, id).position.x;
    expect(x("site-30")).toBeLessThan(x("server"));
    expect(x("dev-11")).toBeGreaterThan(x("server"));
  });
});

describe("mesh links", () => {
  it("draws direct and relayed links between devices", () => {
    const t = { ...topo(), mesh: { enabled: true, links: [{ a: 11, b: 12, state: "direct" as const }] } };
    const g = buildGraph(t, { group: null });
    const e = g.edges.find((x) => x.id === "mesh-11-12");
    expect(e).toMatchObject({ source: "dev-11", target: "dev-12" });
    expect(e?.data.mesh).toBe("direct");
  });

  it("ignores links when devices are collapsed into groups", () => {
    const t = { ...topo(), mesh: { enabled: true, links: [{ a: 11, b: 12, state: "direct" as const }] } };
    expect(buildGraph(t, { group: null, collapseOver: 2 }).edges.some((e) => e.id.startsWith("mesh-"))).toBe(false);
  });
});
