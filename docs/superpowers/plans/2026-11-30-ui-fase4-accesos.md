# NetLoom 2.0 UI — Fase 4: Accesos — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One place to decide who reaches what: a group × network matrix with a local draft, a plain-language review step and a single "apply", plus an access checker ("¿pasa esta conexión?").

**Architecture:** New `routers/access.py` + `services/access_service.py`: `GET /api/access/matrix`, `POST /api/access/changes` (one transaction over `GroupNetworkAccess`, then the existing `apply_permission_changes`, plus an audit entry), `POST /api/access/check` (uses `compile_allowed_cidrs` and explains which rule decides). Frontend `pages/access/` (matrix page, review dialog, checker). The 1.x Policies (group→group / group→IP group rules) and IP Groups pages stay as the "Reglas" and "Recursos" sub-pages of the Accesos section via the context panel.

**Spec:** §5.3 "Accesos", §5.4 `access/check` and `access/changes`. Mockup artboard "2 · Accesos". Port rules are out of scope (decided with Juan).

## Global Constraints

- Branch `feat/ui-fase4` on top of `feat/ui-fase3`. Paths `/api/access/...` (codebase convention).
- Cell values: `allow` (Permitido), `deny` (Bloqueado explícito), `none` (sin regla → bloqueado por defecto). Click cycles none → allow → deny → none.
- Nothing is sent until "Revisar y aplicar"; the review lists every change in plain Spanish with the number of devices affected; "Descartar" restores the server state.
- Batch apply is atomic: if any change refers to a missing group/network, nothing is written (400).
- When the firewall is off, the page says the matrix is not being enforced.
- Navigation: Accesos section routes become `/access` (Matriz), `/policies` (Reglas), `/ip-groups` (Recursos); rail link → `/access`.

## Review Focus

1. Conflicting draft edits on the same cell (allow then none) collapse to the net change only; a cell returned to its original value is not "pending". → frontend test.
2. Batch with an unknown network id writes nothing. → backend test.
3. Checker on an IP outside every network says "no pertenece a ninguna red" instead of "bloqueado por regla". → backend test.
4. Checker with firewall off says allowed because the firewall is off. → backend test.
5. A group with zero devices still appears in the matrix (rules can be prepared before adding devices). → backend test.

### Task 1: Access API — `GET /api/access/matrix`, `POST /api/access/changes`, `POST /api/access/check`
Schemas: `AccessMatrix {firewall_enabled, groups:[{id,name,device_count}], networks:[{id,name,subnet,site_name|null}], cells:[{group_id,network_id,action}]}`; `AccessChanges {changes:[{group_id,network_id,action:"allow"|"deny"|"none"}]}` → `AccessMatrix`; `AccessCheckRequest {peer_id, ip}` → `AccessCheckResult {allowed: bool, reason: "firewall_off"|"allowed"|"denied"|"no_rule"|"no_network"|"disabled", network_id|null, network_name|null, via: [str]}`.
- [ ] Tests (`tests/test_access.py`): matrix lists empty groups and cells; changes upsert/delete atomically and call apply once; unknown network → 400 and DB unchanged; check: allowed via group (via == ["Grupo Soporte"]), explicit deny → denied, IP outside networks → no_network, firewall off → allowed/firewall_off, disabled device → disabled.
- [ ] RED → implement → GREEN → commit.

### Task 2: Matrix page with draft, review and apply
`pages/access/AccessPage.tsx`, `AccessMatrix.tsx`, `ReviewDialog.tsx`, `access.test.tsx`; `api/access.ts`; nav + App route `/access`; i18n `access.*`.
- [ ] Tests: cells render with their state; clicking cycles and marks the cell pending with count "1 cambio sin aplicar"; clicking back to original removes pending; review dialog lists "Ventas podrá entrar a LAN Planta (2 equipos)" and "Aplicar" sends exactly the net changes; "Descartar" restores; firewall-off banner.
- [ ] RED → implement → GREEN → commit.

### Task 3: Access checker
`pages/access/AccessCheck.tsx` (+ tests in `access.test.tsx`): device select + IP input → result card (Permitido / Bloqueado + reason text + via).
- [ ] Tests: submitting shows "Permitido · por Grupo Soporte"; no_network shows its message; invalid IP shows a field error without calling the API.
- [ ] RED → implement → GREEN → commit, push, PR.
