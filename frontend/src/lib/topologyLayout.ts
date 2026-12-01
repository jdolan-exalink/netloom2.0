import type { Topology } from "@/types/topology";

export type MapNodeType = "server" | "site" | "lan" | "device" | "group";
export type MapState = "up" | "down" | "pending" | "off";

interface BaseNodeData {
  label: string;
  sub: string;
  state: MapState;
  /** Original id in the topology (peer / network / group id). */
  refId: number | null;
  count?: number;
}

/** React Flow requires node data to be a Record<string, unknown>. */
export type MapNodeData = BaseNodeData & { highlight: boolean; dim: boolean } & Record<string, unknown>;

export interface MapNode {
  id: string;
  type: MapNodeType;
  data: MapNodeData;
  position: { x: number; y: number };
}

export interface MapEdge {
  id: string;
  source: string;
  target: string;
  data: { state: MapState; highlight: boolean; dim: boolean; mesh?: "direct" | "relayed" };
}

export interface MapGraph {
  nodes: MapNode[];
  edges: MapEdge[];
}

export const NODE_W = 220;
export const NODE_H = 64;
/** Left-to-right columns: LANs, sites, server, devices. */
const COLUMN: Record<MapNodeType, number> = { lan: 0, site: 1, server: 2, device: 3, group: 3 };

export function buildGraph(t: Topology, opts: { group: number | null; collapseOver?: number }): MapGraph {
  const sel = opts.group;
  const selected = sel === null ? null : t.groups.find((g) => g.id === sel) ?? null;
  const litNets = new Set(selected?.reach ?? []);
  const litDevices = new Set(selected?.device_ids ?? []);
  const litSites = new Set(t.networks.filter((n) => litNets.has(n.id) && n.site_id !== null).map((n) => n.site_id as number));
  const filtering = selected !== null;

  const nodes: MapNode[] = [];
  const edges: MapEdge[] = [];
  const node = (id: string, type: MapNodeType, data: BaseNodeData, highlight = false) =>
    nodes.push({ id, type, position: { x: 0, y: 0 }, data: { ...data, highlight, dim: filtering && !highlight } });
  const edge = (source: string, target: string, state: MapState, highlight = false) =>
    edges.push({ id: `${source}->${target}`, source, target, data: { state, highlight, dim: filtering && !highlight } });

  node("server", "server", { label: "NetLoom", sub: t.server.endpoint, state: "up", refId: null }, filtering);

  for (const s of t.sites) {
    const state: MapState = !s.is_enabled ? "off" : s.online ? "up" : "down";
    const lit = litSites.has(s.id);
    node(`site-${s.id}`, "site", { label: s.name, sub: "", state, refId: s.id }, lit);
    edge(`site-${s.id}`, "server", state, lit);
  }
  for (const n of t.networks) {
    const lit = litNets.has(n.id);
    node(`lan-${n.id}`, "lan", { label: n.name, sub: n.subnet, state: "up", refId: n.id }, lit);
    edge(n.site_id !== null ? `site-${n.site_id}` : "server", `lan-${n.id}`, "up", lit);
  }

  const deviceState = (d: Topology["devices"][number]): MapState =>
    !d.is_enabled ? "off" : !d.online ? "down" : d.config_state === "applied" ? "up" : "pending";

  if (opts.collapseOver !== undefined && t.devices.length > opts.collapseOver) {
    const buckets = [
      ...t.groups.map((g) => ({ id: `grp-${g.id}`, ref: g.id, label: g.name, devs: t.devices.filter((d) => d.group_ids.includes(g.id)) })),
      { id: "grp-none", ref: null, label: "", devs: t.devices.filter((d) => d.group_ids.length === 0) },
    ].filter((b) => b.devs.length > 0);
    for (const b of buckets) {
      const online = b.devs.filter((d) => d.online).length;
      const lit = b.ref !== null && b.ref === sel;
      node(b.id, "group", { label: b.label, sub: `${online}/${b.devs.length}`, state: online > 0 ? "up" : "down", refId: b.ref, count: b.devs.length }, lit);
      edge("server", b.id, online > 0 ? "up" : "down", lit);
    }
  } else {
    for (const d of t.devices) {
      const lit = litDevices.has(d.id);
      const state = deviceState(d);
      node(`dev-${d.id}`, "device", { label: d.name, sub: d.assigned_ip.split("/")[0], state, refId: d.id }, lit);
      edge("server", `dev-${d.id}`, state, lit);
    }
    // Mesh links reported by agents: device <-> device, drawn on top of the hub edges.
    const shown = new Set(t.devices.map((d) => d.id));
    for (const l of t.mesh?.links ?? []) {
      if (!shown.has(l.a) || !shown.has(l.b)) continue;
      edges.push({
        id: `mesh-${l.a}-${l.b}`,
        source: `dev-${l.a}`,
        target: `dev-${l.b}`,
        data: { state: "up", highlight: false, dim: filtering && !(litDevices.has(l.a) && litDevices.has(l.b)), mesh: l.state },
      });
    }
  }
  return { nodes, edges };
}

type Dagre = typeof import("@dagrejs/dagre");
let dagreMod: Promise<Dagre> | null = null;

/** Load the layout engine only when a map is drawn. */
function getDagre(): Promise<Dagre> {
  dagreMod ??= import("@dagrejs/dagre").then((m) => ((m as unknown as { default?: Dagre }).default ?? m) as Dagre);
  return dagreMod;
}

/**
 * Layered left-to-right layout (dagre, MIT). Columns are enforced by orienting every
 * edge from the lower column to the higher one with minlen = column distance.
 */
export async function layoutGraph(g: MapGraph): Promise<MapGraph> {
  const dagre = await getDagre();
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({ rankdir: "LR", ranksep: 90, nodesep: 22, marginx: 10, marginy: 10 });
  graph.setDefaultEdgeLabel(() => ({}));
  const column = new Map(g.nodes.map((n) => [n.id, COLUMN[n.type]]));
  for (const n of g.nodes) graph.setNode(n.id, { width: NODE_W, height: NODE_H });
  for (const e of g.edges) {
    if (e.id.startsWith("mesh-")) continue; // same-column links must not create ranks
    const a = column.get(e.source) ?? 0;
    const b = column.get(e.target) ?? 0;
    const [from, to] = a <= b ? [e.source, e.target] : [e.target, e.source];
    graph.setEdge(from, to, { minlen: Math.max(1, Math.abs(b - a)) });
  }
  dagre.layout(graph);
  return {
    nodes: g.nodes.map((n) => {
      const p = graph.node(n.id);
      return p ? { ...n, position: { x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 } } : n;
    }),
    edges: g.edges,
  };
}
