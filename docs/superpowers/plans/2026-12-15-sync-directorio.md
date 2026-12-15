# Sincronización con AD Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** Altas, bajas y grupos de AD en NetLoom sin esperar al login.
**Architecture:** `directory_sync_service.reconcile` aplica una lista de personas del directorio; `fetch_ad` la arma por LDAP; el líder la corre cada N minutos.
**Tech Stack:** FastAPI, SQLAlchemy, ldap3, React/TS.
**Spec:** docs/superpowers/specs/2026-12-15-sync-directorio-design.md

## Global Constraints
- Nunca tocar cuentas locales, superadmins ni `admin`. Freno: vacío con mapeos, o > 50 % (y > 3) a desactivar.

## Review Focus
1. Un AD que responde vacío o a medias (caída parcial, filtro mal puesto).
2. Persona desactivada a mano por un admin que sigue habilitada en AD.
3. Persona en mapeos de dos organizaciones.
4. Usuario local con el mismo nombre que uno de AD.
5. Dos nodos (HA) corriendo la sincronización.

### Task 1: Modelo, migración y reconcile
- [ ] Tests de reconcile: alta con grupos y organización; grupos actualizados; deshabilitada en AD → desactivada con equipos apagados y sesiones revocadas; fuera de los grupos (con/sin exigir pertenencia); reactivación solo de las desactivadas por la sync; locales/superadmin/admin intactos; freno (vacío y > 50 %).
- [ ] Implementar; migración up/down/up. Commit.

### Task 2: LDAP, run/run_if_due, bucle, alerta, API
- [ ] Tests: `fetch_ad` con ldap3 MOCK_SYNC (o conexión falsa) arma usuarios, grupos y deshabilitados; `run_if_due` respeta el intervalo; error → last_result con error y alerta; API GET/PUT/run y RBAC.
- [ ] Implementar. Commit.

### Task 3: Panel (AdPage → Sincronización). Tests, vitest, tsc, build. Commit.

### Task 4: Documentación (CHANGELOG, ROADMAP).
