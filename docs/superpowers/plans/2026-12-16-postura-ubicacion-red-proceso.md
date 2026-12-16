# Postura por ubicación, red y proceso Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans.

**Goal:** Tres requisitos nuevos en los checks de postura por regla: país, rangos de red y
procesos corriendo.
**Architecture:** columnas JSON en `posture_checks`; IP pública guardada en `peers`;
`geoip_service` lee una mmdb de países; `posture_service.evaluate` suma las tres reglas con un
contexto de origen; el poller (vuelta de alertas) y el heartbeat actualizan la IP y reevalúan
solo si cambió.
**Tech Stack:** FastAPI, SQLAlchemy, Alembic, maxminddb, React/TS, TanStack Query, react-i18next.
**Spec:** docs/superpowers/specs/2026-12-16-postura-ubicacion-red-proceso-design.md

## Global Constraints
- Sin dato = no cumple, con un mensaje que diga por qué.
- No se incluye ni se descarga ninguna base GeoIP.
- IPs no públicas (privadas, CGNAT, loopback) no cuentan como IP pública.
- Reevaluar por IP solo cuando cambia.
- Migración `6e0c0de00001` ← `9057e0c40001`.

## Review Focus
1. Allow/deny con país desconocido: no cumple en los dos.
2. Redes locales: allow = contenida; deny = superpuesta.
3. Dual-stack: la IP de WireGuard no salta a la de la API cada heartbeat.
4. `GET /config`: bloque `posture` compatible (campo nuevo `processes`).
5. PATCH con `null` borra el requisito.

### Task 1: GeoIP
- [ ] Tests: fixture mmdb mínima (escritor propio en tests); `lookup` da país, privado/CGNAT y
  sin base = desconocido con motivo; `status` con tipo y fecha; recarga al cambiar el archivo.
- [ ] `maxminddb` en requirements, `geoip_db_path` en config, `geoip_service`. Commit.

### Task 2: Modelo, migración y evaluación
- [ ] Tests: ubicación allow/deny/desconocido; IP pública allow/deny; redes locales
  contenida/superpuesta/sin dato; procesos corriendo/apagado/sin dato/otra plataforma.
- [ ] Columnas + migración up/down; reglas en `posture_service.evaluate` con contexto de origen.
  Commit.

### Task 3: IP pública y reevaluación
- [ ] Tests: el heartbeat guarda la IP de la API (ignora privadas); el poller guarda la de
  WireGuard y manda sobre la API; reevalúa y reaplica solo si cambió; base GeoIP nueva reevalúa.
- [ ] `note_public_ip`, `track_endpoints`, hook en `watch_alerts` y en el heartbeat. Commit.

### Task 4: API
- [ ] Tests: CRUD con los campos nuevos y validación (422); PATCH `null` borra;
  `/api/posture-checks/geoip`; `PeerResponse` con IP/país; reporte con `local_networks` y
  `processes`; `GET /config` trae `posture.processes` (test exacto actualizado).
- [ ] Implementar. Commit.

### Task 5: Panel
- [ ] Tests (Vitest): secciones Ubicación/Red/Procesos en el formulario (chips, país por nombre,
  CIDR inválido rechazado); resumen en la lista; estado de la base GeoIP; detalle del equipo con
  IP pública y país.
- [ ] i18n es/en. tsc, vitest, build. Commit.

### Task 6: Documentación
- [ ] CLIENT_API (campos nuevos, `posture.processes`, qué implementan las apps, cómo conseguir la
  base), CHANGELOG (Unreleased, migración). Commit.
