import {
  Background,
  BaseEdge,
  Controls,
  getBezierPath,
  Handle,
  Position,
  ReactFlow,
  type EdgeProps,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Building2, Laptop, Network, Server, Users } from "lucide-react";
import { useTheme } from "@/contexts/ThemeContext";
import type { MapEdge, MapNode, MapNodeType, MapState } from "@/lib/topologyLayout";
import { cn } from "@/lib/utils";

const DOT: Record<MapState, string> = {
  up: "bg-success",
  down: "bg-outline",
  pending: "bg-warning",
  off: "bg-outline-variant",
};
const STROKE: Record<MapState, string> = {
  up: "var(--md-success)",
  down: "var(--md-outline)",
  pending: "var(--md-warning)",
  off: "var(--md-outline-variant)",
};
const ICON: Record<MapNodeType, typeof Laptop> = { server: Server, site: Building2, lan: Network, device: Laptop, group: Users };

function MapNodeView({ data, type, selected }: NodeProps & { data: MapNode["data"]; type: MapNodeType }) {
  const Icon = ICON[type];
  return (
    <div
      className={cn(
        "flex h-16 w-[220px] items-center gap-3 rounded-m3-lg border px-3 shadow-lg transition-opacity",
        type === "server" ? "bg-primary-container text-on-primary-container" : "bg-surface-1 text-on-surface",
        data.highlight ? "border-primary border-2" : selected ? "border-primary" : "border-outline-variant",
        data.dim && "opacity-30",
      )}
    >
      <Handle type="target" position={Position.Left} className="!size-1.5 !border-0 !bg-outline" />
      <span className="relative flex size-9 shrink-0 items-center justify-center rounded-m3-md bg-surface-2">
        <Icon className="size-[18px]" aria-hidden />
        <span className={cn("absolute -top-0.5 -right-0.5 size-2.5 rounded-full ring-2 ring-surface-1", DOT[data.state])} aria-hidden />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-bold">{data.label}</span>
        <span className="block truncate font-mono text-[11px] text-on-surface-variant">{data.sub}</span>
      </span>
      <Handle type="source" position={Position.Right} className="!size-1.5 !border-0 !bg-outline" />
      {type === "device" && (
        <>
          <Handle id="mesh-out" type="source" position={Position.Right} className="!opacity-0" />
          <Handle id="mesh-in" type="target" position={Position.Right} className="!opacity-0" />
        </>
      )}
    </div>
  );
}

function MapEdgeView({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data }: EdgeProps & { data?: MapEdge["data"] }) {
  const [path] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const state = data?.state ?? "up";
  return (
    <BaseEdge
      path={path}
      style={{
        stroke: data?.highlight ? "var(--md-primary)" : STROKE[state],
        strokeWidth: data?.highlight ? 3.5 : 2,
        strokeDasharray: state === "down" || state === "off" ? "7 6" : undefined,
        opacity: data?.dim ? 0.2 : 0.9,
      }}
    />
  );
}

/** Direct device-to-device link (mesh): an arc on the right of the device column. */
function MeshEdgeView({ sourceX, sourceY, targetX, targetY, data }: EdgeProps & { data?: MapEdge["data"] }) {
  const bulge = 70 + Math.abs(targetY - sourceY) * 0.15;
  const path = `M ${sourceX} ${sourceY} C ${sourceX + bulge} ${sourceY}, ${targetX + bulge} ${targetY}, ${targetX} ${targetY}`;
  const direct = data?.mesh === "direct";
  return (
    <BaseEdge
      path={path}
      style={{
        stroke: direct ? "var(--md-secondary)" : "var(--md-outline)",
        strokeWidth: direct ? 2.5 : 1.5,
        strokeDasharray: direct ? undefined : "4 5",
        opacity: data?.dim ? 0.2 : 0.95,
      }}
    />
  );
}

const nodeTypes = { server: MapNodeView, site: MapNodeView, lan: MapNodeView, device: MapNodeView, group: MapNodeView };
const edgeTypes = { state: MapEdgeView, mesh: MeshEdgeView };

interface Props {
  nodes: MapNode[];
  edges: MapEdge[];
  onSelect: (n: MapNode) => void;
}

/** LANs sit left of their gateway: draw those edges LAN → gateway so they don't loop back. */
function orient(e: MapEdge) {
  if (e.id.startsWith("mesh-")) return { ...e, type: "mesh", sourceHandle: "mesh-out", targetHandle: "mesh-in" };
  return e.target.startsWith("lan-") ? { ...e, source: e.target, target: e.source, type: "state" } : { ...e, type: "state" };
}

export function MapCanvas({ nodes, edges, onSelect }: Props) {
  const { theme } = useTheme();
  return (
    <ReactFlow
      nodes={nodes}
      edges={edges.map(orient)}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodeClick={(_, n) => onSelect(n as MapNode)}
      nodesDraggable={false}
      nodesConnectable={false}
      fitView
      fitViewOptions={{ padding: 0.15 }}
      minZoom={0.2}
      colorMode={theme === "light" ? "light" : "dark"}
    >
      <Background gap={22} size={1} color="var(--md-surface-3)" />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}
