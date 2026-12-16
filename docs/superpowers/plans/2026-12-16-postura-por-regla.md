# Postura por regla Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** Checks de postura con nombre, por organización, que las reglas allow exigen.
**Architecture:** `posture_checks` + vínculos con `policies` y `group_network_access`; el
resultado por equipo queda en `peers.posture_check_results`; `compile_access` saltea los allow
cuyos checks el equipo no cumple.
**Tech Stack:** FastAPI, SQLAlchemy, Alembic, React/TS, TanStack Query, react-i18next.
**Spec:** docs/superpowers/specs/2026-12-16-postura-por-regla-design.md

## Global Constraints
- Misma evaluación que la postura global (`posture_service.evaluate`), sin duplicar reglas.
- Sitios, servidores y exentos no se evalúan. Sin dato o viejo = no cumple.
- Deny nunca lleva checks. Checks y regla en la misma organización.
- La cuarentena global no cambia.

## Review Focus
1. Allow con check + deny en la misma red: sigue ganando el deny.
2. Política `both`/`inbound`: el check se evalúa en el equipo que gana el acceso.
3. Mesh: un equipo que no cumple no recibe el enlace directo que esa regla abría.
4. Check de otra organización en una regla: 404/422.
5. Borrar un check usado: 409 salvo `force`; borrar grupo/red/política limpia vínculos.

### Task 1: Modelo, migración y evaluación
- [ ] Tests: evaluar un check con el adaptador; `refresh` guarda resultados por check, reaplica
  cuando cambian (también en modo warn), no reaplica si no cambian; reporte viejo = unknown.
- [ ] `PostureCheck`, tablas de vínculo, `peers.posture_check_results`, migración up/down.
- [ ] Commit.

### Task 2: Compilador
- [ ] Tests: allow de matriz y de política (grupo y recurso) con check: cumple/no cumple/sin
  dato/exento/sitio; deny gana; mesh sin enlace; `AccessRules.skipped` explica qué check falló.
- [ ] Implementar en `compile_access`. Commit.

### Task 3: API
- [ ] Tests: CRUD + auditoría + conteos; nombre único por org; org admin solo ve los suyos; 409 y
  `force`; `posture_check_ids` en políticas (deny → 422, allow→deny suelta), en
  `/groups/{id}/networks` y en `/access/changes` + matriz; `/access/check` con `reason=posture`;
  `PeerResponse.posture_checks`; reaplica permisos al editar.
- [ ] Implementar. Commit.

### Task 4: Panel
- [ ] Tests (Vitest): sección "Checks por regla" lista/crea/edita/borra; selector "Postura
  requerida" en el editor de reglas y en la celda de la matriz; detalle del equipo con resultados.
- [ ] i18n es/en. tsc, vitest, build. Commit.

### Task 5: Documentación
- [ ] CLIENT_API (postura), CHANGELOG (Unreleased). Commit.
