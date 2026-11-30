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
  data: { state: MapState; highlight: boolean; dim: boolean };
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
  }
  return { nodes, edges };
}

type Elk = InstanceType<typeof import("elkjs/lib/elk.bundled.js").default>;
let elk: Promise<Elk> | null = null;

/** ELK is ~1.5 MB: load it only when a map is drawn. */
function getElk(): Promise<Elk> {
  elk ??= import("elkjs/lib/elk.bundled.js").then((m) => new m.default());
  return elk;
}

export async function layoutGraph(g: MapGraph): Promise<MapGraph> {
  const res = await (await getElk()).layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.partitioning.activate": "true",
      "elk.layered.spacing.nodeNodeBetweenLayers": "90",
      "elk.spacing.nodeNode": "22",
      "elk.edgeRouting": "SPLINES",
    },
    children: g.nodes.map((n) => ({
      id: n.id,
      width: NODE_W,
      height: NODE_H,
      layoutOptions: { "elk.partitioning.partition": String(COLUMN[n.type]) },
    })),
    edges: g.edges.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  });
  const pos = new Map((res.children ?? []).map((c) => [c.id, { x: c.x ?? 0, y: c.y ?? 0 }]));
  return { nodes: g.nodes.map((n) => ({ ...n, position: pos.get(n.id) ?? n.position })), edges: g.edges };
}
