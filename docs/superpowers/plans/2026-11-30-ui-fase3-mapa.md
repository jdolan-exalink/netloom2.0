# NetLoom 2.0 UI — Fase 3: Mapa automático — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The home page (`/`) becomes the automatic network map from the mockup: summary cards, a React Flow canvas laid out by ELK (sites with their LANs ← server → devices), group highlighting from the context panel and a detail panel per node.

**Architecture:** New read-only endpoint `GET /api/topology` built in `services/topology_service.py` from existing models, `wg_service.get_peer_statuses()` and `policy_compiler.compile_allowed_cidrs()` (so the map shows exactly what the firewall applies). Frontend: `lib/topologyLayout.ts` (pure: topology → nodes/edges with ELK positions), `pages/map/` (page, custom nodes, detail panel, group filter). The 1.x dashboard content (traffic charts) stays reachable below the map.

**Tech Stack:** FastAPI, `@xyflow/react` 12, `elkjs` 0.9, TanStack Query, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-ui-redesign-design.md` §5.3 "Mapa", §5.4 `topology`. Mockup artboard "1 · Mapa".

## Global Constraints

- Branch `feat/ui-fase3` on top of `feat/ui-fase2`.
- Endpoint path follows the codebase convention `/api/...` (not `/api/v1`): `GET /api/topology`, admin auth (`require_password_changed`).
- Truthfulness (spec anti-goal): an edge is "up" only if WireGuard `is_online`; reach comes only from `compile_allowed_cidrs`; nothing is inferred.
- Group highlight colors use `--md-primary`; states use `success` / `outline` / `warning` like Equipos.
- Above 150 devices, devices collapse into one node per group (expand on click).
- All copy in i18n (`map.*`).

## Review Focus

1. Empty install (no peers, no networks): map shows only the server node and an onboarding hint, no crash. → backend + frontend tests.
2. Firewall disabled (default in 1.x): every device reaches every network; the UI says "Firewall desactivado: todos llegan a todo" instead of pretending policies apply. → backend test (flag) + frontend test.
3. A LAN network with no gateway peer (local LAN of the server) hangs from the server node, not from a site. → layout test.
4. Disabled devices are drawn dimmed and never as "up". → layout test.
5. A device in several groups is highlighted when any of its groups is selected. → layout test.

---

### Task 1: `GET /api/topology`

**Files:** Create `backend/app/schemas/topology.py`, `backend/app/services/topology_service.py`, `backend/app/routers/topology.py`; Modify `backend/app/main.py`; Test `backend/tests/test_topology.py`.

**Interfaces — Produces (JSON):**
```
Topology {
  server: { endpoint: str, address: str, firewall_enabled: bool }
  sites: [{ id: int (peer id), name, is_enabled, online: bool, last_handshake: int, network_ids: [int] }]
  networks: [{ id, name, subnet, site_id: int | null }]       # site_id = Network.peer_id
  devices: [{ id, name, owner: str|null, device_type, assigned_ip, is_enabled, online: bool,
              last_handshake: int, config_state: "applied"|"pending"|"error", group_ids: [int], reach: [network_id] }]
  groups: [{ id, name, device_ids: [int], reach: [network_id] }]   # reach = union of members' reach
}
```
`build_topology(db, statuses: dict[str, PeerStatus]) -> Topology` (pure apart from db); router calls it with `get_peer_statuses()`.
Reach: a network is reached when its `subnet` is in `compile_allowed_cidrs(db, peer_id)`. System/server peers are excluded from devices; `branch_office` peers are sites.

- [ ] Tests: empty DB → no sites/devices/networks, server present; one site with LAN + two devices in group "Soporte" with firewall on and an allow grant → group reach == [lan.id], device online from statuses; firewall off → every device reaches every network and `firewall_enabled` false; disabled device has `online` false even if status says online; network without peer → `site_id` null.
- [ ] RED → implement → GREEN (full pytest) → commit `feat(api): topology endpoint for the network map`.

### Task 2: Layout helper

**Files:** Create `frontend/src/lib/topologyLayout.ts`, `frontend/src/lib/topologyLayout.test.ts`, `frontend/src/types/topology.ts`; add deps `@xyflow/react`, `elkjs`.

**Interfaces — Produces:** `buildGraph(t: Topology, opts: { group: number | null; collapseOver?: number }): { nodes: MapNode[]; edges: MapEdge[] }` (no positions); `layoutGraph(g): Promise<{ nodes: MapNode[] (with position); edges }>` using ELK `layered`, direction RIGHT, sites/LANs left, server middle, devices right. `MapNode = { id: string ("server" | "site-<id>" | "lan-<id>" | "dev-<id>" | "grp-<id>"), type: "server"|"site"|"lan"|"device"|"group", data: {...; dim: boolean; highlight: boolean; state: "up"|"down"|"pending"|"off"} }`; `MapEdge = { id, source, target, data: { state, highlight, dim } }`.

- [ ] Tests: LAN with `site_id` null connects to `server`; with site connects to `site-<id>`; disabled device `state` "off"; selecting a group highlights its devices + reached LANs/sites and dims the rest; device in two groups highlighted for either; >collapseOver devices → one `grp-*` node per group (+ "Sin grupo"); `layoutGraph` gives every node a finite position and server x between sites and devices.
- [ ] RED → implement → GREEN → commit `feat(ui): topology graph + ELK layout`.

### Task 3: Map page

**Files:** Create `frontend/src/pages/map/MapPage.tsx`, `MapNodes.tsx`, `MapDetail.tsx`, `map.test.tsx`; Modify `frontend/src/App.tsx` (`/` → `MapPage`), `frontend/src/components/shell/nav.ts` (map section context panel: group filter is in-page), i18n.

Page: header ("Mapa de la red" + "+ Agregar equipo" → `/peers`), 4 summary cards (equipos conectados x/y, sitios en línea x/y, cambios sin aplicar n, firewall on/off), canvas (React Flow, fitView, zoom controls, no attribution in the way: `proOptions={{ hideAttribution: true }}` is MIT-allowed only for sponsors — keep attribution), group pills above the canvas ("Todos" + groups), detail panel on node click (server / site / LAN / device content as mockup, "Ver detalle" → `/peers` with device selected via `?id=`), firewall-off banner. The 1.x dashboard charts move to a collapsible "Tráfico" section below.

- [ ] Tests (React Flow mocked to a list of node buttons, topology API mocked): renders server + nodes; clicking group "Soporte" marks its device node `data-highlight`; clicking a device shows its reach list; firewall off shows the banner; empty topology shows the onboarding hint.
- [ ] RED → implement → GREEN (+ typecheck, build) → commit `feat(ui): automatic network map home`.
