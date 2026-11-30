# NetLoom 2.0 UI — Fase 2: Equipos — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the 1.x Peers page at `/peers` with the "Equipos" screen from the approved mockup: NetBird-style table with search and filter pills, and a side detail panel that separates the three states (conectado / túnel / configuración) and explains what the device can reach.

**Architecture:** Backend adds two fields to `PeerResponse` (`last_seen_at`, `last_handshake`). Frontend adds a pure state helper (`lib/deviceState.ts`), a new page module `pages/devices/` (page, table, filters, detail panel) and moves the existing 1.x dialogs/wizards out of `PeersPage.tsx` unchanged into `pages/devices/legacyDialogs.tsx` so no feature is lost.

**Tech Stack:** FastAPI/pydantic, React 19, TanStack Query, Tailwind 4 tokens from fase 1, react-i18next, Vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-11-30-ui-redesign-design.md` §5.3 "Equipos", §5.5 glossary. Mockup artboard "3 · Equipos" in https://claude.ai/artifact/2BFrHuren1YCwYpJ7EwBTV.

## Global Constraints

- Branch `feat/ui-fase2`, based on `feat/ui-fase1`.
- Only M3 role utilities in new code (`bg-surface-1`, `text-on-surface-variant`, `bg-primary-container`, `text-success|warning|danger`, `rounded-m3-*`, `font-mono` for IPs/keys/revisions). No legacy alias names in new files.
- All copy through i18n (`es` + `en`, same keys). Glossary: peer → equipo, branch office → sitio, group → grupo, revision → revisión.
- Touch targets ≥ 44 px; table usable at 375 px (horizontal scroll inside the table box only).
- No 1.x capability lost: create road warrior / branch office, edit, groups, QR, config download, MikroTik script, regenerate keys, enable/disable, revoke, config-sync dialog.
- State thresholds: **conectado** = `last_seen_at` within 180 s (client API heartbeat); **túnel** = backend `is_online` (WireGuard handshake < 180 s); **configuración** = `sync_status` green → al día, yellow → pendiente, red → error.

## Review Focus

1. Device that never contacted the API and never handshaked (`last_seen_at=null`, `last_handshake=0`) shows "Nunca" in both, not "hace 56 años". → test in Task 2.
2. Branch office / router devices (no client app) never have `last_seen_at`: "conectado" must show "No aplica", not "No". → test in Task 2.
3. Search with uppercase / partial IP (`"100.169.0.1"` must not match only exactly) and empty results show an empty state, not a blank table. → test in Task 3.
4. System peer (`is_system`, the server itself) is not listed as a device. → test in Task 3.
5. Destructive actions (revoke, regenerate keys) ask for confirmation naming the device. → test in Task 4.

---

### Task 1: Backend — expose `last_seen_at` and `last_handshake`

**Files:** Modify `backend/app/schemas/peer.py` (`PeerResponse` + `from_orm_peer`); Test `backend/tests/test_peer_response.py`.

**Interfaces — Produces:** `PeerResponse.last_seen_at: datetime | None` (from `peer.last_seen_at`), `PeerResponse.last_handshake: int` (epoch seconds from `wg_status.last_handshake`, `0` when none). Frontend type `Peer` gains `last_seen_at: string | null; last_handshake: number`.

- [ ] Step 1: test `from_orm_peer(peer_with_last_seen, wg_status=SimpleNamespace(is_online=True, last_handshake=1700000000, rx_bytes=0, tx_bytes=0, endpoint=None))` → `.last_seen_at == peer.last_seen_at`, `.last_handshake == 1700000000`; without wg_status → `0`.
- [ ] Step 2: run → FAIL. Step 3: implement. Step 4: run → PASS, full `pytest` (only the 2 Windows chmod tests may fail). Step 5: commit `feat(api): expose last_seen_at and last_handshake on peers`.

### Task 2: `deviceState` helper

**Files:** Create `frontend/src/lib/deviceState.ts`, `frontend/src/lib/deviceState.test.ts`; Modify `frontend/src/types/peer.ts`.

**Interfaces — Produces:**
`type Presence = "yes" | "no" | "never" | "na"`; `type ConfigState = "applied" | "pending" | "error"`;
`deviceState(peer: Peer, nowMs: number): { connected: Presence; tunnel: Presence; config: ConfigState; lastSeenAgoS: number | null; handshakeAgoS: number | null }`;
`formatAgo(seconds: number | null, t: TFunction): string` ("hace 12 s", "hace 3 min", "hace 2 h", "hace 4 d", null → "Nunca").

- [ ] Step 1 tests: last_seen 60 s ago → connected "yes"; 600 s → "no"; null → "never"; branch_office → "na"; `is_online` true → tunnel "yes"; false with handshake>0 → "no"; handshake 0 → "never"; sync green/yellow/red → applied/pending/error; `formatAgo(null)` → "Nunca", `formatAgo(45)` → "hace 45 s", `formatAgo(7200)` → "hace 2 h".
- [ ] Steps 2–5: RED, implement, GREEN, commit `feat(ui): device state helper`.

### Task 3: Equipos list (table, search, filters)

**Files:** Create `frontend/src/pages/devices/DevicesPage.tsx`, `DeviceTable.tsx`, `DeviceFilters.tsx`, `devices.test.tsx`; Modify `frontend/src/App.tsx` (`/peers` → `DevicesPage`), `frontend/src/i18n/{es,en}.json` (`devices.*`).

**Interfaces — Produces:** `filterDevices(peers: Peer[], query: string, filter: DeviceFilter, now: number): Peer[]` with `type DeviceFilter = "all" | "connected" | "disconnected" | "pending"` (exported from `DeviceFilters.tsx`); `<DevicesPage/>`.

Layout (mockup): header "Equipos" + subtitle + primary button "+ Agregar equipo" (menu: Usuario remoto / Sitio → opens existing wizards). Search input (name, owner username, IP, OS; case-insensitive substring). Pills with counts: Todos / Conectados (tunnel yes) / Desconectados (tunnel no|never) / Sin aplicar (config pending|error). Table columns: Equipo (icon by device_type, name, owner · OS), IP VPN (mono), Grupos (chips, max 2 + "+N"), Túnel (dot + ago), Configuración (pill). Row is a button-like row: click or Enter opens detail. Empty state when no results.

- [ ] Step 1 tests (`devices.test.tsx`, API mocked with `vi.mock("@/api/peers")` and `@/api/groups`): renders rows for 3 devices and not the `is_system` one; typing "LUCIA" leaves 1 row; typing "100.169.0.1" matches `100.169.0.14` (substring); "Sin aplicar" pill shows only the yellow one with count 1; query with no match shows "No hay equipos que coincidan".
- [ ] Steps 2–5: RED, implement, GREEN (+ `npm test`, `npm run typecheck`), commit `feat(ui): devices list with search and filters`.

### Task 4: Device detail panel + actions (no 1.x feature lost)

**Files:** Create `frontend/src/pages/devices/DeviceDetail.tsx`, `frontend/src/pages/devices/legacyDialogs.tsx` (moved verbatim from `PeersPage.tsx`: `QrCodeDialog`, `ConfigSyncDialog`, `EditPeerForm`, `RoadWarriorWizard`, `BranchOfficeWizard`, `StepIndicator`, `PeerStatusDot` if used), `frontend/src/pages/devices/detail.test.tsx`; Delete `frontend/src/pages/PeersPage.tsx`.

**Interfaces — Consumes:** `deviceState`, `formatAgo` (Task 2); `peersApi.getPermissions`, `toggle`, `regenerateKeys`, `revoke`, `updateGroups`, `configUrl`, `mikrotikConfigUrl`.

Panel (desktop: right column 360 px; phone: full-width sheet below the list with a "Volver" button): kind + name + owner/group line; three state tiles (Conectado / Túnel / Configuración with ago text, color by state: success / outline / warning / danger); "A qué puede llegar" from `getPermissions` (`final_cidrs`, each with its source: group name or "excepción"); actions: Descargar configuración, Código QR, Script MikroTik (branch offices only), Editar, Grupos, Aplicar configuración (opens ConfigSyncDialog when pending), Regenerar claves (confirm), Suspender/Activar (toggle), Eliminar (confirm, danger).

- [ ] Step 1 tests: selecting a device shows its three tiles with "Nunca" for a never-seen device and "No aplica" for a branch office's Conectado; permissions list renders `10.10.10.0/24 · Grupo Soporte`; clicking "Eliminar" opens a dialog containing the device name and calls `revoke` only after confirming; "Regenerar claves" also requires confirmation.
- [ ] Steps 2–5: RED, implement, GREEN (+ full `npm test`, `typecheck`, `build`), commit `feat(ui): device detail panel with three states and actions`.
